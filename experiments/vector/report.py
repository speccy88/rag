"""Render the retained vector trial JSONL as a standalone report."""

import argparse
import html
import json
import math
from pathlib import Path


def format_value(value, places=2):
    return '—' if value is None else f'{value:,.{places}f}'


def metric(cell):
    return '—' if not cell else f"{cell['matched']:,}/{cell['expected']:,}"


def latency(cell):
    if not cell:
        return '—'
    return f"{cell['p50_ms']:.2f} / {cell['p95_ms']:.2f} ({cell['samples']})"


def outcome(record):
    all_queries = record.get('all')
    filtered = record.get('filtered')
    disk = record.get('bytes')
    disk = None if disk is None else disk / 2**20
    values = [html.escape(record['engine']), f"{record['n']:,}", html.escape(record['status']),
              latency(all_queries), metric(all_queries), latency(filtered), metric(filtered), format_value(record.get('build_ms')),
              format_value(record.get('reopen_ms')), format_value(disk)]
    return '<tr>' + ''.join(f'<td>{value}</td>' for value in values) + '</tr>'


def marks(records):
    measured = [record for record in records if record.get('all') and record['n'] == max(row['n'] for row in records)]
    if not measured:
        return ''
    maximum = max(record['all']['p95_ms'] for record in measured)
    bars = []
    for record in sorted(measured, key=lambda item: item['all']['p95_ms']):
        value = record['all']['p95_ms']
        span = math.log10(1 + value) / math.log10(1 + maximum) * 100
        bars.append(f"<li><span>{html.escape(record['engine'])}</span><meter min='0' max='100' value='{span:.4f}'></meter><span>{value:.2f} ms</span></li>")
    return "<h2>Warm unfiltered p95 at {:,} vectors</h2><p>Bar lengths use log(1 + milliseconds).</p><ul class='bars'>{}</ul>".format(measured[0]['n'], ''.join(bars))


def render(source, destination):
    records = [json.loads(line) for line in source.read_text(encoding='utf-8').splitlines() if line.strip()]
    table = ''.join(outcome(record) for record in records)
    chart = marks(records)
    hardware = source.with_name('host.json')
    cpu = html.escape(json.loads(hardware.read_text(encoding='utf-8'))['processor']) if hardware.is_file() else 'Native Windows x64 host'
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Windows CPU vector storage evaluation</title>
<style>
body {{ margin: 0 auto; max-width: 78rem; padding: 2rem 1rem; color: #172937; background: #fafbfc; font: 16px/1.6 'Segoe UI', sans-serif; }}
h1, h2 {{ line-height: 1.2; }}
.scroll {{ overflow: auto; }} table {{ width: 100%; border-collapse: collapse; background: white; font-variant-numeric: tabular-nums; }}
td, th {{ text-align: left; padding: .45rem .65rem; border-bottom: 1px solid #dce4ea; white-space: nowrap; }}
th {{ background: #eaf0f4; }} .bars {{ max-width: 46rem; padding: 0; }}
.bars li {{ display:grid; gap: 1rem; grid-template-columns: 10rem 1fr 6rem; align-items: center; list-style: none; }}
meter {{ width: 100%; height: 1.4rem; }} a {{ color:#076184; }}
</style>
<h1>Windows CPU vector storage evaluation</h1>
<p>{cpu}. The benchmark uses seeded synthetic 384-dimensional unit vectors and returns 10 cosine neighbors. The exact FP32 NumPy reference supplies neighbor IDs.</p>
{chart}
<h2>Engine comparison</h2>
<div class="scroll"><table><thead><tr>
<th>Mode</th><th>Vectors</th><th>Status</th><th>All p50 / p95 ms (n)</th><th>All neighbors</th>
<th>Filtered p50 / p95 ms (n)</th><th>Filtered neighbors</th><th>Build ms</th><th>Reopen ms</th><th>Stored MiB</th>
</tr></thead><tbody>{table}</tbody></table></div>
<p>Neighbor overlap is shown as the observed and possible matches. The same query IDs run twice for each scope. Filtering admits one of five row buckets before ranking. The engine metrics share the host with concurrent project work. Disk includes materialized approved rows and any external sidecar.</p>
<p><a href="{html.escape(source.name, quote=True)}">Raw comparison JSONL</a></p>
</html>""", encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    render(args.source, args.destination)
