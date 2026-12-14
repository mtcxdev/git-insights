"""Portable, passive exports of the shared report contract."""
from __future__ import annotations

import csv
import html
import io
import json
import string

FORMATS = ("json", "csv", "markdown", "html")


def text_value(value):
    if value is None:
        return "Unavailable"
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=True, sort_keys=True)


def table(report):
    result = report["result"]
    if isinstance(result, dict):
        return ["metric", "value"], [[key, value] for key, value in result.items()]
    if not isinstance(result, list) or any(not isinstance(row, dict) for row in result):
        raise ValueError("Invalid report result.")
    cols = list(dict.fromkeys(key for row in result for key in row))
    return cols, [[row.get(key) for key in cols] for row in result]


def csv_cell(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    text = text_value(value)
    if text.lstrip().startswith(("=", "+", "-", "@", "\uff1d", "\uff0b", "\uff0d", "\uff20")) or text.startswith(("\t", "\r", "\n")):
        return "'" + text
    return text


def markdown_cell(value):
    return "".join("&#" + str(ord(c)) + ";" if c in string.punctuation or ord(c) < 32 or ord(c) == 127 else c
                   for c in text_value(value))


def evidence_document(report, format):
    """Render V2 evidence as sections, never a JSON object in a table cell."""
    result = report["result"]
    blocks = []
    def heading(value, level=2):
        blocks.append(("heading", level, value))
    def paragraph(value):
        blocks.append(("paragraph", value))
    def label(value):
        return value.replace("_", " ").capitalize()
    def table_block(columns, rows):
        if rows:
            blocks.append(("table", columns, rows))
        else:
            paragraph("No matching records.")
    def simple(value):
        return not isinstance(value, (list, dict))
    def fields(value, depth=0):
        if depth > 5:
            paragraph("Nested data omitted. Download JSON for full evidence.")
        elif isinstance(value, dict):
            table_rows = [[label(k), v] for k, v in value.items() if simple(v)]
            if table_rows:
                table_block(["Metric", "Value"], table_rows)
            for k, v in value.items():
                if not simple(v):
                    heading(label(k), 3)
                    fields(v, depth+1)
        elif isinstance(value, list):
            if all(simple(v) for v in value):
                table_block(["Value"], [[v] for v in value])
            elif all(isinstance(v, dict) and all(simple(x) for x in v.values()) for v in value):
                keys = list(dict.fromkeys(k for v in value for k in v))
                table_block([label(k) for k in keys], [[v.get(k) for k in keys] for v in value])
            else:
                for v in value:
                    fields(v, depth+1)
        else:
            paragraph(text_value(value))
    heading("Repository analysis", 1)
    metadata = report.get("context", {}).get("github_metadata") or {}
    paragraph(metadata.get("full_name", "Repository snapshot"))
    scope = report.get("scope", {})
    table_block(["Snapshot", "Value"], [["Revision", scope.get("resolved_revision")],
        ["History since", scope.get("since") or "All available dates"],
        ["History until", scope.get("until") or "Latest scanned commit"],
        ["Shallow history", report.get("shallow")]])
    heading("Executive summary")
    overview = result["sections"].get("overview", {}).get("metrics") or {}
    if type(overview.get("commits")) is int and type(overview.get("contributors")) is int:
        paragraph(f"The scanned history contains {overview['commits']} commits from {overview['contributors']} recorded contributors.")
    paragraph("Evidence coverage: " + text_value(result.get("coverage", {}).get("status")) + ". AI interpretation is not included.")
    for name, evidence in result["sections"].items():
        heading(label(name))
        paragraph("Evidence: " + text_value(evidence.get("status")) + (" — " + label(evidence["reason"]) if evidence.get("reason") else ""))
        fields(evidence.get("metrics"))
    heading("Analysis limitations")
    paragraph("Static findings are indicators, not confirmed defects. Tests and deployments were not executed.")
    fields(result.get("coverage", {}).get("not_collected", []))
    if format == "markdown":
        lines = []
        for block in blocks:
            if block[0] == "heading":
                lines.append("#" * block[1] + " " + markdown_cell(block[2]))
            elif block[0] == "paragraph":
                lines.append(markdown_cell(block[1]))
            else:
                cols, rows = block[1:]
                lines.extend(["| " + " | ".join(map(markdown_cell, cols)) + " |",
                              "| " + " | ".join("---" for _ in cols) + " |"])
                lines.extend("| " + " | ".join(map(markdown_cell, r)) + " |" for r in rows)
            lines.append("")
        return "\n".join(lines)
    esc = lambda v: html.escape(text_value(v), quote=True)
    out = ["<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>",
           "<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'\">",
           "<title>Git Insights report</title><style>body{font:16px system-ui;max-width:960px;margin:40px auto;padding:0 20px;line-height:1.6}table{border-collapse:collapse;width:100%}td,th{padding:8px;border-bottom:1px solid #ddd;text-align:left;overflow-wrap:anywhere}section{overflow:auto}</style></head><body>"]
    for block in blocks:
        if block[0] == "heading":
            out.append(f"<h{block[1]}>{esc(block[2])}</h{block[1]}>")
        elif block[0] == "paragraph":
            out.append("<p>" + esc(block[1]) + "</p>")
        else:
            cols, rows = block[1:]
            out.append("<section><table><thead><tr>" + "".join("<th>" + esc(v) + "</th>" for v in cols) + "</tr></thead><tbody>")
            out.extend("<tr>" + "".join("<td>" + esc(v) + "</td>" for v in row) + "</tr>" for row in rows)
            out.append("</tbody></table></section>")
    return "".join(out) + "</body></html>\n"


def export_report(report: dict, format: str) -> str:
    if format not in FORMATS:
        raise ValueError("Unsupported report export format.")
    if format == "json":
        return json.dumps(report, ensure_ascii=True, indent=2) + "\n"
    if report.get("schema_version") == 2:
        if format == "csv":
            raise ValueError("Comprehensive reports require a section-level CSV export.")
        return evidence_document(report, format)
    columns, rows = table(report)
    if format == "csv":
        output = io.StringIO(newline="")
        writer = csv.writer(output, lineterminator="\r\n")
        if columns:
            writer.writerow([csv_cell(x) for x in columns])
            writer.writerows([csv_cell(x) for x in row] for row in rows)
        return output.getvalue()
    metadata = {k: v for k, v in report.items() if k != "result"}
    if format == "markdown":
        lines = ["# Git Insights report", "", "## Context", ""]
        lines += [f"- **{markdown_cell(k)}:** {markdown_cell(v)}" for k,v in metadata.items()]
        lines += ["", "## Results", ""]
        if columns:
            lines += ["| " + " | ".join(map(markdown_cell, columns)) + " |",
                      "| " + " | ".join("---" for _ in columns) + " |"]
            lines += ["| " + " | ".join(map(markdown_cell,row)) + " |" for row in rows]
        else:
            lines.append("No matching results.")
        return "\n".join(lines) + "\n"
    esc = lambda x: html.escape(text_value(x), quote=True)
    header = "".join("<th scope='col'>" + esc(c) + "</th>" for c in columns)
    body = "".join("<tr>" + "".join("<td>" + esc(c) + "</td>" for c in row) + "</tr>" for row in rows)
    context = "".join("<dt>"+esc(k)+"</dt><dd>"+esc(v)+"</dd>" for k,v in metadata.items())
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'\">"
            "<title>Git Insights report</title><style>"
            "body{font:15px system-ui;max-width:1100px;margin:40px auto;padding:0 20px;color:#202322}"
            "table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:10px;border-bottom:1px solid #ddd;overflow-wrap:anywhere}"
            "dd{margin:0 0 12px;overflow-wrap:anywhere}dt{font-weight:bold}section{overflow:auto}"
            "</style></head><body><h1>Git Insights report</h1><h2>Context</h2><dl>"+context+
            "</dl><h2>Results</h2><section>"+("<table><thead><tr>"+header+"</tr></thead><tbody>"+body+
            "</tbody></table>" if columns else "<p>No matching results.</p>")+"</section><footer><a href='https://github.com/sponsors/mtcxdev' rel='noopener noreferrer'>Sponsor Git Insights (optional)</a></footer></body></html>\n")
