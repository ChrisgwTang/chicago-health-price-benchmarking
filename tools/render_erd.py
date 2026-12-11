#!/usr/bin/env python3
"""Render the two data-model diagrams in README.md (mermaid erDiagram blocks under
§5.1 OLTP and §5.2 OLAP) to PNG with Graphviz, so the zip has image files and the
diagrams cannot drift from the README.

Usage:  python tools/render_erd.py            # writes docs/figures/erd_*.png (+ .dot)
Needs:  graphviz `dot` on PATH (brew install graphviz / apt install graphviz)
"""
from __future__ import annotations

import html
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "docs" / "figures"

DIAGRAMS = [  # (README heading that precedes the block, output name, title)
    ("### 5.1 OLTP", "erd_oltp_3nf_cloudsql",
     "Cloud SQL (Postgres 16): operational store, 3NF"),
    ("### 5.2 OLAP", "erd_olap_star_snowflake",
     "Snowflake MART: star schema (fact grain: one published price x POS x modifier set)"),
]

REL = re.compile(r"^\s*(\w+)\s+([|}o]{2})(--|\.\.)([|{o]{2})\s+(\w+)\s*:\s*\"?([^\"]*)\"?\s*$")
ENT_START = re.compile(r"^\s*(\w+)\s*\{\s*$")
ATTR = re.compile(r"^\s*(\w+)\s+(\w+)(?:\s+(PK|FK|UK)(?:\s*,\s*(PK|FK|UK))?)?(?:\s+\"([^\"]*)\")?\s*$")

# mermaid cardinality marker -> graphviz arrowhead (crow's foot)
LEFT = {"||": "teetee", "|o": "teeodot", "o|": "teeodot", "}|": "crowtee", "}o": "crowodot"}
RIGHT = {"||": "teetee", "|o": "teeodot", "o|": "teeodot", "|{": "crowtee", "o{": "crowodot"}


def mermaid_block(readme: str, heading: str) -> str:
    start = readme.index(heading)
    m = re.search(r"```mermaid\s*\n(.*?)```", readme[start:], re.S)
    if not m:
        raise SystemExit(f"no mermaid block after {heading!r}")
    return m.group(1)


def parse(block: str):
    entities: dict[str, list[tuple[str, str, str, str]]] = {}
    rels = []
    current = None
    for line in block.splitlines():
        if not line.strip() or line.strip() == "erDiagram":
            continue
        if current:
            if line.strip() == "}":
                current = None
                continue
            a = ATTR.match(line)
            if a:
                keys = ",".join(k for k in (a.group(3), a.group(4)) if k)
                # mermaid attribute lines are "type name [PK|FK] ["note"]"
                entities[current].append((a.group(2), a.group(1), keys, a.group(5) or ""))
            continue
        m = ENT_START.match(line)
        if m:
            current = m.group(1)
            entities.setdefault(current, [])
            continue
        r = REL.match(line)
        if r:
            rels.append(r.groups())
            for name in (r.group(1), r.group(5)):
                entities.setdefault(name, [])
    return entities, rels


def entity_label(name: str, attrs) -> str:
    head = "#1f4e79" if name.startswith("FACT") else "#2e86ab"
    rows = [f'<TR><TD COLSPAN="3" BGCOLOR="{head}"><FONT COLOR="white"><B>{name}</B></FONT></TD></TR>']
    for col, typ, keys, note in attrs:
        bold = ("<B>", "</B>") if "PK" in keys else ("", "")
        extra = f" ({html.escape(note)})" if note else ""
        rows.append(
            f'<TR><TD ALIGN="LEFT">{bold[0]}{html.escape(col)}{bold[1]}</TD>'
            f'<TD ALIGN="LEFT"><FONT COLOR="#555555">{html.escape(typ)}{extra}</FONT></TD>'
            + (f'<TD ALIGN="LEFT"><FONT COLOR="#b5651d">{keys}</FONT></TD></TR>' if keys
               else '<TD> </TD></TR>'))
    return f'<<TABLE BORDER="0" CELLBORDER="1" CELLSPACING="0" CELLPADDING="3">{"".join(rows)}</TABLE>>'


def to_dot(entities, rels, title: str) -> str:
    out = ["digraph ERD {",
           '  graph [rankdir=LR, splines=true, nodesep=0.5, ranksep=1.0, fontname="Helvetica",'
           f' labelloc=t, fontsize=16, label="{title}"];',
           '  node [shape=plain, fontname="Helvetica", fontsize=10];',
           '  edge [fontname="Helvetica", fontsize=9, color="#666666", dir=both];']
    for name, attrs in entities.items():
        out.append(f"  {name} [label={entity_label(name, attrs)}];")
    for left, lcard, line, rcard, right, label in rels:
        style = "dashed" if line == ".." else "solid"
        out.append(f'  {left} -> {right} [arrowtail={LEFT.get(lcard, "none")}, '
                   f'arrowhead={RIGHT.get(rcard, "none")}, style={style}, '
                   f'label="{html.escape(label)}"];')
    out.append("}")
    return "\n".join(out)


def main() -> None:
    readme = (REPO / "README.md").read_text()
    OUT.mkdir(parents=True, exist_ok=True)
    for heading, name, title in DIAGRAMS:
        entities, rels = parse(mermaid_block(readme, heading))
        dot = to_dot(entities, rels, title)
        (OUT / f"{name}.dot").write_text(dot)
        subprocess.run(["dot", "-Tpng", "-Gdpi=170", "-o", str(OUT / f"{name}.png"),
                        str(OUT / f"{name}.dot")], check=True)
        print(f"wrote docs/figures/{name}.png ({len(entities)} tables, {len(rels)} relationships)")


if __name__ == "__main__":
    main()
