<#
Kiasume installer for Windows (macOS / Linux: install.sh).

  irm https://raw.githubusercontent.com/leemjm92/kiasume/main/install.ps1 | iex
  .\install.ps1                      # from a clone: set up (or update) that clone
                                     # (if scripts are blocked: powershell -ExecutionPolicy Bypass -File install.ps1)

Installs what's missing (git, uv, Claude Code, Google Chrome), asking first; installers that need
admin rights show Windows' UAC prompt. Then gets the code (the latest release), the prebuilt web UI,
your config, your password, and starts the UI. Safe to rerun: it skips what's done and offers to
update to a newer release.

Options: -Dir PATH (where to clone, default ~\kiasume)  -ProfileId ID (your profile id)
         -Yes (answer yes to every install question)    -NoStart (install only: no password,
         source check or UI start; used by CI)
With irm | iex, pass options like: & ([scriptblock]::Create((irm <url>))) -ProfileId alex
#>
param(
    [string]$Dir = $(if ($env:KIASUME_DIR) { $env:KIASUME_DIR } else { Join-Path $HOME "kiasume" }),
    [string]$ProfileId = "",
    [switch]$Yes,
    [switch]$NoStart
)

# Not "Stop": Windows PowerShell 5.1 then fails on anything a native command writes to stderr.
# Native commands are checked by exit code (Run); cmdlets that must succeed say -ErrorAction Stop.
$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"  # Invoke-WebRequest is very slow with its progress bar
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$RepoUrl = "https://github.com/leemjm92/kiasume"
$UiUrl = "http://127.0.0.1:18780"

function Say($msg) { Write-Host ""; Write-Host "==> $msg" -ForegroundColor Cyan }
function Note($msg) { Write-Host "    $msg" }
function Die($msg) { throw "error: $msg" }  # not exit: under irm | iex that closes the window
function Have($name) { [bool](Get-Command $name -ErrorAction SilentlyContinue) }

function Ask($question) {
    if ($Yes) { return $true }
    $a = Read-Host "$question [Y/n]"
    return -not ($a -match '^[nN]')
}

function Run {
    # A native command, failing the script if it fails: Run { uv sync }
    param([scriptblock]$Command, [string]$What = "$Command")
    & $Command
    if ($LASTEXITCODE -ne 0) { Die "failed ($LASTEXITCODE): $What" }
}

function Refresh-Path {
    # Installers update the registry PATH, not this session's.
    $machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $user = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = (@((Join-Path $HOME ".local\bin"), $machine, $user) | Where-Object { $_ }) -join ";"
}

function Winget-Install($id, $what) {
    if (-not (Have winget)) { Die "winget is missing; install $what yourself, then rerun" }
    Note "(Windows may ask for permission to install)"
    Run { winget install --id $id -e --source winget --accept-package-agreements --accept-source-agreements } "winget install $id"
    Refresh-Path
}

function Need-Git {
    if (Have git) { return }
    if (-not (Ask "git is missing (Claude Code needs it too). Install Git for Windows?")) { Die "git is required" }
    Winget-Install "Git.Git" "Git for Windows"
    if (-not (Have git)) { Die "git installed but isn't on PATH; open a new terminal and rerun" }
}

function Is-Checkout($path) {
    if (-not $path) { return $false }
    $py = Join-Path $path "pyproject.toml"
    return (Test-Path $py) -and (Select-String -Path $py -Pattern '^name = "kiasume"' -Quiet)
}

function Latest-Tag {
    $out = git ls-remote --tags --refs --sort=-v:refname $RepoUrl "v*" 2>$null
    if ($LASTEXITCODE -ne 0 -or -not $out) { return "" }
    return (@($out)[0] -split "refs/tags/")[1]
}

function Get-Code {
    if (Is-Checkout $PSScriptRoot) { $script:Dir = $PSScriptRoot }
    elseif (Is-Checkout $PWD.Path) { $script:Dir = $PWD.Path }
    $tag = Latest-Tag
    if (Is-Checkout $Dir) {
        Say "Using the code in $Dir"
        $now = git -C $Dir describe --tags --exact-match 2>$null
        if ($LASTEXITCODE -eq 0 -and $tag -and $now -ne $tag) {
            if (git -C $Dir status --porcelain --untracked-files=no) {
                Note "$tag is out, but this clone has local changes; leaving it on $now"
            } elseif (Ask "Update from $now to $tag?") {
                Run { git -C $Dir fetch -q --tags } "git fetch"
                Run { git -C $Dir -c advice.detachedHead=false checkout -q $tag } "git checkout $tag"
            }
        }
        return
    }
    if (Test-Path $Dir) { Die "$Dir exists but isn't a kiasume clone; pass -Dir somewhere else" }
    if ($tag) {
        Say "Downloading kiasume $tag into $Dir"
        Run { git -c advice.detachedHead=false clone -q --branch $tag $RepoUrl $Dir } "git clone"
    } else {
        Say "Downloading kiasume (main) into $Dir"
        Run { git clone -q $RepoUrl $Dir } "git clone"
    }
}

function Need-Uv {
    if (Have uv) { return }
    if (-not (Ask "uv (installs Python and the app's packages; no admin needed) is missing. Install it?")) { Die "uv is required" }
    Run { powershell -NoProfile -ExecutionPolicy ByPass -Command "irm https://astral.sh/uv/install.ps1 | iex" } "uv installer"
    Refresh-Path
    if (-not (Have uv)) { Die "uv installed but isn't on PATH; open a new terminal and rerun" }
}

function Need-Claude {
    if (Have claude) { return }
    if (-not (Ask "Claude Code (ranking and drafting run on your Claude subscription) is missing. Install it?")) {
        Die "Claude Code is required"
    }
    Run { powershell -NoProfile -ExecutionPolicy ByPass -Command "irm https://claude.ai/install.ps1 | iex" } "Claude Code installer"
    Refresh-Path
    if (-not (Have claude)) { Die "Claude Code installed but isn't on PATH; open a new terminal and rerun" }
}

function Chrome-Installed {
    foreach ($root in @($env:LOCALAPPDATA, $env:ProgramFiles, ${env:ProgramFiles(x86)})) {
        if ($root -and (Test-Path (Join-Path $root "Google\Chrome\Application\chrome.exe"))) { return $true }
    }
    return $false
}

function Need-Chrome {
    if (Chrome-Installed) { return }
    if (-not (Have winget)) {
        Note "no winget to install Google Chrome; PDFs will use Playwright's Chromium instead"
        $script:ChromiumFallback = $true
        return
    }
    if (Ask "Google Chrome (prints resume and cover-letter PDFs) is missing. Install it?") {
        Winget-Install "Google.Chrome" "Google Chrome"
    } else {
        Note "skipped: PDFs won't work until Chrome is installed"
    }
}

function Node-Ok {
    if (-not ((Have node) -and (Have npm))) { return $false }
    return [int](node -p "process.versions.node.split('.')[0]") -ge 20
}

function Get-Frontend {
    $tag = git describe --tags --exact-match 2>$null
    if ($LASTEXITCODE -eq 0 -and $tag) {
        $zip = Join-Path ([IO.Path]::GetTempPath()) "kiasume-frontend.zip"
        try {
            Invoke-WebRequest -UseBasicParsing -ErrorAction Stop -OutFile $zip "$RepoUrl/releases/download/$tag/kiasume-frontend.zip"
            Say "Web UI: the prebuilt one from release $tag"
            if (Test-Path frontend\dist) { Remove-Item -Recurse -Force frontend\dist }
            Expand-Archive -Path $zip -DestinationPath frontend\dist -Force -ErrorAction Stop
            Remove-Item $zip
            return
        } catch {
            Note "no prebuilt web UI for $tag"
        }
    }
    Say "Web UI: building it (no prebuilt one for this version)"
    if (-not (Node-Ok)) {
        if (-not (Ask "Building the web UI needs Node.js 20+. Install it?")) { Die "Node.js 20+ is required to build the UI" }
        Winget-Install "OpenJS.NodeJS.LTS" "Node.js"
    }
    Push-Location frontend
    try {
        Run { npm ci --no-audit --no-fund } "npm ci"
        Run { npm run build } "npm run build"
    } finally { Pop-Location }
}

function Write-Config {
    if (Test-Path config.local.toml) { return }
    Say "Your profile id"
    Note "A short lowercase name for you, e.g. alex. It names your folder under data\users\ and"
    Note "can't easily change later."
    $id = $ProfileId
    while ($id -cnotmatch '^[a-z][a-z0-9-]{0,30}$') {
        if ($id) { Note "lowercase letters, digits and dashes only, starting with a letter" }
        $id = Read-Host "Profile id"
    }
    $text = (Get-Content config.local.example.toml -Raw) -replace '(?m)^admin = "yourname"', "admin = `"$id`""
    # No byte-order mark: Windows PowerShell's -Encoding utf8 would add one.
    [IO.File]::WriteAllText((Join-Path $PWD.Path "config.local.toml"), $text, (New-Object Text.UTF8Encoding $false))
    Note "wrote config.local.toml (admin = `"$id`")"
}

function Claude-Login {
    $status = claude auth status 2>$null | Out-String
    if ($status -match '"loggedIn":\s*true') { return }
    if (-not $NoStart) {
        Say "Log in to Claude (ranking and drafting run on your subscription)"
        claude auth login
        if ($LASTEXITCODE -ne 0) { Note "not logged in; run: claude auth login" }
    } else {
        Note "Claude Code isn't logged in yet; run: claude auth login"
    }
}

function Set-Password {
    $users = uv run kiasume user list 2>$null | Out-String
    if ($users.Trim() -and $users -notmatch "\(no password\)") { return }
    Say "Choose a password for the web UI"
    Run { uv run kiasume user passwd } "kiasume user passwd"
}

function Start-Ui {
    Say "Starting the web UI (always on, restarts at login)"
    uv run kiasume schedule install --only ui
    if ($LASTEXITCODE -ne 0) {
        Note "couldn't install the background job; start it by hand with: uv run kiasume ui"
        return
    }
    for ($i = 0; $i -lt 30; $i++) {
        try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 $UiUrl | Out-Null; break } catch { Start-Sleep 1 }
    }
    Start-Process $UiUrl
}

Need-Git
Get-Code
Set-Location $Dir
Need-Uv
Need-Claude
Need-Chrome
Say "Python packages (uv sync)"
Run { uv sync } "uv sync"
if ($ChromiumFallback) {
    Say "Playwright's Chromium, for PDFs"
    Run { uv run playwright install chromium } "playwright install chromium"
}
Get-Frontend
Write-Config
Claude-Login
if (-not $NoStart) {
    Set-Password
    Say "Checking every job source answers (kiasume health)"
    uv run kiasume health
    if ($LASTEXITCODE -ne 0) { Note "some sources didn't answer; the rest still work" }
    Start-Ui
}

Say "Done"
Note "Kiasume is in $Dir"
if (-not $NoStart) {
    Note "Open $UiUrl, log in, and onboarding walks you through your resume and search setup."
} else {
    Note "Next: cd $Dir; uv run kiasume user passwd; uv run kiasume schedule install --only ui"
}
Note "LinkedIn is off; read README.md `"LinkedIn: use at your own risk`" before turning it on."
Note "To update later, run this installer again."
