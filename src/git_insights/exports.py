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


def export_report(report: dict, format: str) -> str:
    if format not in FORMATS:
        raise ValueError("Unsupported report export format.")
    if format == "json":
        return json.dumps(report, ensure_ascii=True, indent=2) + "\n"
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
