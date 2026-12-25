import os

# pymupdf (reading and joining PDFs) loads onnxruntime, which otherwise contacts Microsoft's telemetry
# service. Set before anything imports it; a value you set yourself wins.
os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")
