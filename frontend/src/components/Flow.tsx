// Your applications as a Sankey: Applied on the left, each hiring step reached to the right, and where
// they ended ("Rejected", "No reply", "Waiting") branching off at the step it happened. Steps and an
// accepted offer in the accent hue, other endings neutral; every node labelled with its count, and the
// hovered or tapped band's numbers written out underneath. Plain SVG, scrolls sideways on a phone.
import { useState } from 'react'
import { STAGE_TEXT } from '@/lib/tracker'
import type { Stats } from '@/lib/types'
import { cn } from '@/lib/utils'

const STEPS = ['applied', 'acknowledged', 'assessment', 'interview', 'offer']
const ENDS = ['accepted', 'waiting', 'declined', 'withdrawn', 'rejected', 'no_reply']
const END_TEXT: Record<string, string> = { ...STAGE_TEXT, waiting: 'Waiting', withdrawn: 'Withdrew' }
const W = 720, H = 280, NODE = 10, GAP = 14, LABEL = 120

type Node = { id: string; col: number; value: number; y: number; h: number; end: boolean; good: boolean }
type Link = Stats['flow'][number] & { sy: number; ty: number; h: number }

const label = (id: string) => (id.includes('@') ? END_TEXT[id.split('@')[0]] : STAGE_TEXT[id as 'applied'])
const describe = (id: string) => {
  if (!id.includes('@')) return label(id)
  const [end, at] = id.split('@')
  return `${END_TEXT[end]} ${end === 'waiting' ? 'at' : 'after'} ${STAGE_TEXT[at as 'applied'].toLowerCase()}`
}

function layout(flow: Stats['flow']) {
  const ids = [...new Set(flow.flatMap(l => [l.source, l.target]))]
  const steps = STEPS.filter(s => ids.includes(s))
  const col = (id: string): number => id.includes('@') ? col(id.split('@')[1]) + 1 : steps.indexOf(id)
  const sum = (key: 'source' | 'target', id: string) => flow.filter(l => l[key] === id).reduce((n, l) => n + l.count, 0)
  const nodes: Node[] = ids.map(id => ({
    id, col: col(id), value: Math.max(sum('source', id), sum('target', id)), y: 0, h: 0,
    end: id.includes('@'), good: id.startsWith('accepted@'),
  }))
  // Per column: the step first, then endings by where they happened and in ENDS order.
  const rank = (n: Node) => n.end ? 100 * col(n.id.split('@')[1]) + ENDS.indexOf(n.id.split('@')[0]) + 1 : 0
  const cols = Math.max(...nodes.map(n => n.col)) + 1
  const byCol = Array.from({ length: cols }, (_, c) => nodes.filter(n => n.col === c).sort((a, b) => rank(a) - rank(b)))
  const k = Math.min(...byCol.map(c => (H - GAP * (c.length - 1)) / c.reduce((n, x) => n + x.value, 0)))
  for (const c of byCol) {
    let y = 0
    for (const n of c) { n.h = Math.max(2, n.value * k); n.y = y; y += n.h + GAP }
  }
  const x = (c: number) => (cols === 1 ? 0 : (c * (W - NODE - LABEL)) / (cols - 1))
  const at = Object.fromEntries(nodes.map(n => [n.id, n]))
  const links: Link[] = flow.map(l => ({ ...l, sy: 0, ty: 0, h: l.count * k }))
  for (const n of nodes) {  // stack each node's bands by the height of the node they lead to / come from: fewest crossings
    let out = n.y, inn = n.y
    for (const l of links.filter(l => l.source === n.id).sort((a, b) => at[a.target].y - at[b.target].y || at[a.target].col - at[b.target].col)) {
      l.sy = out; out += l.h
    }
    for (const l of links.filter(l => l.target === n.id).sort((a, b) => at[a.source].y - at[b.source].y)) {
      l.ty = inn; inn += l.h
    }
  }
  return { nodes, links, at, x }
}

function band(x0: number, x1: number, sy: number, ty: number, h: number) {
  const m = (x0 + x1) / 2
  return `M${x0},${sy}C${m},${sy} ${m},${ty} ${x1},${ty}L${x1},${ty + h}C${m},${ty + h} ${m},${sy + h} ${x0},${sy + h}Z`
}

export function Flow({ flow, total }: { flow: Stats['flow']; total: number }) {
  const [hover, setHover] = useState<string | null>(null)  // a link "source>target" or a node id
  if (!flow.length) return null
  const { nodes, links, at, x } = layout(flow)
  const pct = (n: number) => `${Math.round((n / total) * 100)}%`
  const lit = (l: Link) => !hover || hover === `${l.source}>${l.target}` || hover === l.source || hover === l.target
  const shown = hover?.includes('>') ? links.find(l => `${l.source}>${l.target}` === hover) : null
  const node = hover && !shown ? at[hover] : null
  return (
    <div className="flex flex-col gap-2">
      <div className="-mx-4 overflow-x-auto px-4">
        <svg viewBox={`-2 -2 ${W + 4} ${H + 4}`} className="h-auto w-full min-w-[560px]" role="img"
          aria-label={links.map(l => `${describe(l.source)} to ${describe(l.target)}: ${l.count}`).join('; ')}
          onPointerLeave={() => setHover(null)}>
          {links.map(l => {
            const key = `${l.source}>${l.target}`
            const t = at[l.target]
            return (
              <path key={key} d={band(x(at[l.source].col) + NODE, x(t.col), l.sy, l.ty, l.h)}
                className={cn('cursor-pointer transition-opacity', t.end && !t.good ? 'fill-muted-foreground' : 'fill-sure')}
                opacity={lit(l) ? (hover ? 0.5 : t.end && !t.good ? 0.2 : 0.3) : 0.08}
                onPointerEnter={() => setHover(key)} onClick={() => setHover(key)} />
            )
          })}
          {nodes.map(n => (
            <g key={n.id} className="cursor-pointer" onPointerEnter={() => setHover(n.id)} onClick={() => setHover(n.id)}>
              <rect x={x(n.col)} y={n.y} width={NODE} height={n.h} rx={2}
                className={n.end && !n.good ? 'fill-muted-foreground' : 'fill-sure'} />
              <text x={x(n.col) + NODE + 6} y={n.y + n.h / 2} dominantBaseline="central"
                className="fill-foreground stroke-card text-[12px] [paint-order:stroke] [stroke-width:4px] [stroke-linejoin:round]">
                {label(n.id)}<tspan className="tabular fill-muted-foreground"> {n.value}</tspan>
              </text>
            </g>
          ))}
        </svg>
      </div>
      <p className="tabular min-h-5 text-sm text-muted-foreground" aria-live="polite">
        {shown ? `${describe(shown.source)} → ${describe(shown.target)}: ${shown.count} of ${total} (${pct(shown.count)})`
          : node ? `${describe(node.id)}: ${node.value} of ${total} (${pct(node.value)})`
            : 'Hover or tap a band for its numbers.'}
      </p>
    </div>
  )
}
