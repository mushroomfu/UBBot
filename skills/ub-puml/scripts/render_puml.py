#!/usr/bin/env python3
"""
render_puml.py — Encode and render PlantUML diagrams to PNG/SVG.

Usage:
  python3 render_puml.py <input.puml> [options]

Options:
  --format png|svg      Output image format (default: png)
  --output PATH         Output file path (default: <input-basename>.<format>)
  --server URL          PlantUML server URL (default: https://www.plantuml.com/plantuml)
  --jar PATH            Local plantuml.jar path; renders locally via java -jar

Environment variables (lower priority than CLI flags):
  PUML_SERVER           Server URL
  PUML_JAR              Local JAR path
  PUML_FORMAT           Default format

Exit codes:
  0  success
  1  argument error
  2  encoding error
  3  render error (server or jar)
  4  java not found (local jar mode)
"""

import argparse
import os
import subprocess
import sys
import urllib.request
import urllib.error
import zlib
import shutil

# PlantUML uses its own base64 variant with this alphabet (positions 0-63):
#   0-9 -> '0'-'9'  (0-9)
#   A-Z -> 'A'-'Z'  (10-35)
#   a-z -> 'a'-'z'  (36-61)
#   '-'  -> 62
#   '_'  -> 63
_PLANTUML_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-_"


def _plantuml_b64encode(data: bytes) -> str:
    """Encode bytes using PlantUML's custom base64 (no padding)."""
    result = []
    for i in range(0, len(data), 3):
        chunk = data[i : i + 3]
        n = len(chunk)
        b0 = chunk[0]
        b1 = chunk[1] if n > 1 else 0
        b2 = chunk[2] if n > 2 else 0
        triple = (b0 << 16) | (b1 << 8) | b2
        result.append(_PLANTUML_ALPHABET[(triple >> 18) & 0x3F])
        result.append(_PLANTUML_ALPHABET[(triple >> 12) & 0x3F])
        if n > 1:
            result.append(_PLANTUML_ALPHABET[(triple >> 6) & 0x3F])
        if n > 2:
            result.append(_PLANTUML_ALPHABET[triple & 0x3F])
    return "".join(result)


def encode_plantuml(text: str) -> str:
    """Encode diagram text using PlantUML's deflate + custom base64 scheme."""
    compressed = zlib.compressobj(9, zlib.DEFLATED, -zlib.MAX_WBITS)
    data = compressed.compress(text.encode("utf-8")) + compressed.flush()
    return _plantuml_b64encode(data)


def render_server(puml_text: str, fmt: str, server_url: str, output_path: str) -> None:
    """Render via PlantUML server."""
    encoded = encode_plantuml(puml_text)
    url = f"{server_url.rstrip('/')}/{fmt}/{encoded}"

    if "plantuml.com" in server_url:
        print(
            "Warning: rendering via the PUBLIC plantuml.com server — the full "
            "diagram source is sent off-host in the request URL. For internal "
            "or sensitive architecture diagrams, use --jar <plantuml.jar> for "
            "local rendering, or set --server/PUML_SERVER to an internal server.",
            file=sys.stderr,
        )

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "puml-sequence-diagram-skill/1.0"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            if resp.status != 200:
                print(f"Server returned HTTP {resp.status}", file=sys.stderr)
                sys.exit(3)
            data = resp.read()
    except urllib.error.URLError as e:
        print(f"Failed to connect to PlantUML server: {e}", file=sys.stderr)
        sys.exit(3)
    except Exception as e:
        print(f"Unexpected error during server render: {e}", file=sys.stderr)
        sys.exit(3)

    # PlantUML server returns an error image or text on parse errors.
    # For PNG, check if the response starts with PNG magic bytes.
    # For SVG, check if it starts with '<?xml' or '<svg'.
    # Note: a syntax-error PNG (PlantUML draws the error text INTO a valid
    # PNG) still passes the magic check — the server protocol offers no
    # reliable syntax verdict; jar mode does a -syntax pre-check instead.
    if fmt == "png":
        if not data[:8] == b"\x89PNG\r\n\x1a\n":
            print(
                "Error: server response is not a valid PNG. "
                "The PUML source may have a syntax error.",
                file=sys.stderr,
            )
            sys.exit(3)
    elif fmt == "svg":
        text_data = data.decode("utf-8", errors="replace").strip()
        if not (text_data.startswith("<?xml") or text_data.startswith("<svg")):
            print(
                "Error: server response is not valid SVG. "
                "The PUML source may have a syntax error.",
                file=sys.stderr,
            )
            sys.exit(3)

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    with open(output_path, "wb") as f:
        f.write(data)


def render_jar(puml_path: str, fmt: str, jar_path: str, output_dir: str) -> str:
    """Render locally using java -jar plantuml.jar."""
    java_bin = shutil.which("java")
    if not java_bin:
        print("Error: java not found in PATH. Install Java or use server mode.", file=sys.stderr)
        sys.exit(4)

    flag = "-tpng" if fmt == "png" else "-tsvg"
    ext = "png" if fmt == "png" else "svg"

    # Syntax pre-check: PlantUML's normal render mode exits 0 and draws the
    # error text INTO a valid image, so the old returncode/output checks
    # could never catch a syntax error. -syntax prints a syntax verdict and
    # exits non-zero on errors.
    syntax_cmd = [java_bin, "-jar", jar_path, "-syntax", puml_path]
    try:
        syntax_result = subprocess.run(
            syntax_cmd, capture_output=True, text=True, timeout=60,
            encoding="utf-8", errors="replace",
        )
    except subprocess.TimeoutExpired:
        print("Error: PlantUML syntax check timed out (>60s).", file=sys.stderr)
        sys.exit(3)
    if syntax_result.returncode != 0:
        print("Error: PUML syntax error:", file=sys.stderr)
        verdict = (syntax_result.stdout or "").strip() or (syntax_result.stderr or "").strip()
        if verdict:
            print(verdict, file=sys.stderr)
        sys.exit(3)

    cmd = [java_bin, "-jar", jar_path, flag, "-o", output_dir, puml_path]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=60,
            encoding="utf-8", errors="replace",
        )
    except subprocess.TimeoutExpired:
        print("Error: local PlantUML rendering timed out (>60s).", file=sys.stderr)
        sys.exit(3)
    except Exception as e:
        print(f"Error running plantuml.jar: {e}", file=sys.stderr)
        sys.exit(3)

    if result.returncode != 0:
        print(f"plantuml.jar exited with code {result.returncode}", file=sys.stderr)
        if result.stderr:
            print(f"stderr: {result.stderr}", file=sys.stderr)
        sys.exit(3)

    base = os.path.splitext(os.path.basename(puml_path))[0]
    output_path = os.path.join(output_dir, f"{base}.{ext}")
    if not os.path.exists(output_path):
        print(f"Error: expected output {output_path} not found after rendering.", file=sys.stderr)
        sys.exit(3)

    return output_path


def main():
    parser = argparse.ArgumentParser(
        description="Encode and render PlantUML diagrams to PNG/SVG."
    )
    parser.add_argument("input", help="Path to .puml source file")
    parser.add_argument(
        "--format",
        choices=["png", "svg"],
        default=os.environ.get("PUML_FORMAT", "png"),
        help="Output image format (default: png or $PUML_FORMAT)",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Output file path (default: <input-basename>.<format>)",
    )
    parser.add_argument(
        "--server",
        default=os.environ.get("PUML_SERVER", "https://www.plantuml.com/plantuml"),
        help="PlantUML server URL (default: https://www.plantuml.com/plantuml)",
    )
    parser.add_argument(
        "--jar",
        default=os.environ.get("PUML_JAR", None),
        help="Local plantuml.jar path for local rendering",
    )
    args = parser.parse_args()

    if not os.path.isfile(args.input):
        print(f"Error: input file not found: {args.input}", file=sys.stderr)
        sys.exit(1)

    with open(args.input, "r", encoding="utf-8-sig") as f:
        puml_text = f.read()

    if not puml_text.strip().startswith("@startuml"):
        print(
            "Error: file does not start with @startuml. "
            "PlantUML source must begin with @startuml and end with @enduml.",
            file=sys.stderr,
        )
        sys.exit(2)

    if not puml_text.strip().endswith("@enduml"):
        # PlantUML auto-closes a missing @enduml and may still render — the
        # message above promises both markers, so enforce what it says (a
        # truncated file should not render "something").
        print(
            "Error: file does not end with @enduml. "
            "PlantUML source must begin with @startuml and end with @enduml.",
            file=sys.stderr,
        )
        sys.exit(2)

    if args.jar:
        output_dir = (
            os.path.dirname(os.path.abspath(args.output))
            if args.output
            else os.path.dirname(os.path.abspath(args.input)) or "."
        )
        os.makedirs(output_dir, exist_ok=True)
        output_path = render_jar(args.input, args.format, args.jar, output_dir)
        if args.output and args.output != output_path:
            shutil.move(output_path, args.output)
            output_path = args.output
    else:
        output_path = args.output
        if output_path is None:
            base = os.path.splitext(args.input)[0]
            output_path = f"{base}.{args.format}"
        render_server(puml_text, args.format, args.server, output_path)

    print(output_path)


if __name__ == "__main__":
    main()
