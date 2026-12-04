"""Offline human-readable rendering of one firmware/assembly check."""

from html import escape
import json
from pathlib import Path


LABELS = {"pass": "通过", "fail": "不一致", "unknown": "证据不足"}


def render_firmware_report(report):
    checks = report["checks"]
    status = report["status"]
    fw = report.get("firmware", {})
    ordered = sorted(checks, key=lambda c: ("fail", "unknown", "pass").index(c["status"]))
    rows = []
    for item in ordered:
        state = item["status"]
        data = escape(json.dumps(item["evidence"], ensure_ascii=False, indent=2))
        rows.append(f'<tr><td class="{state}">{LABELS[state]}</td>'
                    f'<td><details><summary>{escape(item["message"])}</summary>'
                    f'<p><code>{escape(item["id"])}</code></p><pre>{data}</pre></details></td></tr>')
    pins = []
    for signal in ("SDA", "SCL"):
        item = next((c for c in checks if c["id"] == "FW-" + signal), None)
        if not item:
            continue
        data = item["evidence"]
        pins.append(f'<tr><th scope="row">{signal}</th><td>{escape(data["gpio"])}</td>'
                    f'<td>{escape(data.get("hostPad", "待核对"))}<br>'
                    f'{escape(data.get("hostNet", {}).get("name", ""))}</td>'
                    f'<td>{escape(data["sensorPad"])}<br>{escape(data.get("sensorNet", {}).get("name", ""))}</td>'
                    f'<td class="{item["status"]}">{LABELS[item["status"]]}</td></tr>')
    routes = ("<h2>固件引脚与传感器焊盘</h2><div><table><thead><tr><th>信号</th><th>固件 GPIO</th>"
              "<th>MCU 焊盘及网络</th><th>IMU 焊盘及网络</th><th>连接</th></tr></thead><tbody>"
              + "".join(pins) + "</tbody></table></div>") if pins else ""
    files = "".join(f'<li><code>{escape(Path(v["path"]).name)}</code> · {escape(k)}<br>'
                    f'<small>{escape(v["sha256"])}</small></li>' for k, v in report["files"].items())
    scopes = ["发单 BOM 已提供" if report["orderBom"] == "supplied" else "发单 BOM 未提供",
              "待烧录 BIN 已提供" if report["releaseImage"] == "supplied" else "待烧录 BIN 未提供"]
    limits = "".join(f"<li>{escape(item)}</li>" for item in report.get("limits", []))
    actions = "".join(f"<li>{escape(item)}</li>" for item in report.get("actions", []))
    review = f"<h2>建议复核</h2><ul>{actions}</ul>" if actions else ""
    title = "固件与装配核验"
    return f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>{title} · PCB Doctor</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f4f5f1;color:#192b27;font:16px/1.6 "Source Sans 3",system-ui,sans-serif}}
main{{max-width:1040px;margin:auto;padding:32px 20px 60px}}header{{border-bottom:3px solid #173d35;padding-bottom:18px}}
h1,h2,p{{margin:0 0 .6em}}h1{{font-size:clamp(1.8rem,4vw,2.8rem)}}h2{{font-size:1.25rem;margin-top:1.8em}}
div{{overflow-x:auto}}table{{background:white;width:100%;border-collapse:collapse}}th,td{{padding:10px 12px;text-align:left;border-bottom:1px solid #d7dfd8;vertical-align:top}}
thead{{background:#e1eae3}}td:first-child{{white-space:nowrap}}code,small,pre{{font-family:"IBM Plex Mono",monospace;overflow-wrap:anywhere}}
pre{{white-space:pre-wrap;color:#334841}}.pass{{color:#1a6041}}.fail{{color:#96381c}}.unknown{{color:#75530a}}
summary{{cursor:pointer}}small{{font-size:.82em}}li{{margin:.5em 0}}small,p{{color:#455951}}
</style><main><header><p>PCB Doctor</p><h1>{title} · <span class="{status}">{LABELS[status]}</span></h1>
<p>{escape(report['scope'])}</p><p>{' · '.join(scopes)}</p></header>
{routes}{review}<h2>检查依据</h2><p><code>{escape(fw.get('node', '设备树节点待核对'))}</code></p>
<table><tbody>{''.join(rows)}</tbody></table><h2>输入文件 SHA-256</h2><ul>{files}</ul><h2>核验范围</h2><ul>{limits}</ul></main></html>"""
