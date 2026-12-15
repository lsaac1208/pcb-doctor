"""Packaging, module entry, and EasyEDA extension checks. Python 3.9 stdlib only."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = ROOT / "pyproject.toml"
EXTENSION = ROOT / "easyeda-extension"
BASIS = ROOT / "examples" / "usb-c-cc" / "basis.json"
FAULT = ROOT / "examples" / "usb-c-cc" / "r2-dnp.json"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
GITHUB = "https://github.com/lsaac1208/pcb-doctor"


class _Toml:
    """A small TOML reader for this repository's pyproject. No tomllib."""

    def __init__(self, text):
        self.text = text
        self.length = len(text)
        self.index = 0
        self.root = {}
        self.current = self.root

    def parse(self):
        while True:
            self._skip(newlines=True)
            if self.index >= self.length:
                return self.root
            if self._peek() == "[":
                self._table()
            else:
                self._assignment(self.current)
            self._skip(newlines=False)
            if self.index < self.length and self._peek() == "#":
                self._skip(newlines=True)
                continue
            if self.index < self.length and self._peek() not in "\r\n":
                raise ValueError("TOML 行尾有无法识别的内容，位置 {0}".format(self.index))

    def _peek(self):
        if self.index >= self.length:
            return ""
        return self.text[self.index]

    def _skip(self, newlines):
        while self.index < self.length:
            char = self.text[self.index]
            if char in " \t":
                self.index += 1
            elif char in "\r\n":
                if not newlines:
                    return
                self.index += 1
            elif char == "#":
                while self.index < self.length and self.text[self.index] not in "\r\n":
                    self.index += 1
            else:
                return

    def _table(self):
        self.index += 1
        if self._peek() == "[":
            raise ValueError("不支持数组表")
        keys = self._key_path()
        self._skip(newlines=False)
        if self._peek() != "]":
            raise ValueError("表头没有闭合")
        self.index += 1
        node = self.root
        for key in keys[:-1]:
            child = node.get(key)
            if child is None:
                child = {}
                node[key] = child
            if not isinstance(child, dict):
                raise ValueError("表 {0} 与已有的值冲突".format(key))
            node = child
        leaf = keys[-1]
        if leaf in node and not isinstance(node[leaf], dict):
            raise ValueError("表 {0} 与已有的值冲突".format(leaf))
        if leaf not in node:
            node[leaf] = {}
        self.current = node[leaf]

    def _assignment(self, target):
        keys = self._key_path()
        self._skip(newlines=False)
        if self._peek() != "=":
            raise ValueError("缺少等号，位置 {0}".format(self.index))
        self.index += 1
        value = self._value()
        node = target
        for key in keys[:-1]:
            child = node.get(key)
            if child is None:
                child = {}
                node[key] = child
            if not isinstance(child, dict):
                raise ValueError("键 {0} 与已有的值冲突".format(key))
            node = child
        leaf = keys[-1]
        if leaf in node:
            raise ValueError("重复键 {0}".format(leaf))
        node[leaf] = value

    def _key_path(self):
        keys = []
        while True:
            self._skip(newlines=False)
            keys.append(self._key())
            self._skip(newlines=False)
            if self._peek() != ".":
                return keys
            self.index += 1

    def _key(self):
        if self._peek() in "\"'":
            return self._string()
        start = self.index
        while self.index < self.length and (self.text[self.index].isalnum() or self.text[self.index] in "_-"):
            self.index += 1
        if start == self.index:
            raise ValueError("缺少键，位置 {0}".format(self.index))
        return self.text[start:self.index]

    def _value(self):
        self._skip(newlines=True)
        char = self._peek()
        if char in "\"'":
            return self._string()
        if char == "[":
            return self._array()
        if char == "{":
            return self._inline()
        if self.text.startswith("true", self.index) and not self._continues(self.index + 4):
            self.index += 4
            return True
        if self.text.startswith("false", self.index) and not self._continues(self.index + 5):
            self.index += 5
            return False
        return self._number()

    def _continues(self, pos):
        if pos >= self.length:
            return False
        char = self.text[pos]
        return char.isalnum() or char in "_-"

    def _string(self):
        quote = self.text[self.index]
        self.index += 1
        if self.text.startswith(quote * 2, self.index):
            raise ValueError("不支持多行字符串")
        chars = []
        while self.index < self.length:
            char = self.text[self.index]
            if char == quote:
                self.index += 1
                return "".join(chars)
            if char in "\r\n":
                raise ValueError("字符串没有结束")
            if quote == '"' and char == "\\":
                self.index += 1
                if self.index >= self.length:
                    raise ValueError("字符串转义不完整")
                escaped = self.text[self.index]
                mapping = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"'}
                if escaped not in mapping:
                    raise ValueError("不支持的转义")
                chars.append(mapping[escaped])
            else:
                chars.append(char)
            self.index += 1
        raise ValueError("字符串没有结束")

    def _array(self):
        self.index += 1
        items = []
        while True:
            self._skip(newlines=True)
            if self._peek() == "]":
                self.index += 1
                return items
            items.append(self._value())
            self._skip(newlines=True)
            if self._peek() == ",":
                self.index += 1
                continue
            if self._peek() == "]":
                self.index += 1
                return items
            raise ValueError("数组没有闭合，位置 {0}".format(self.index))

    def _inline(self):
        self.index += 1
        table = {}
        while True:
            self._skip(newlines=True)
            if self._peek() == "}":
                self.index += 1
                return table
            self._assignment(table)
            self._skip(newlines=True)
            if self._peek() == ",":
                self.index += 1
                continue
            if self._peek() == "}":
                self.index += 1
                return table
            raise ValueError("行内表没有闭合，位置 {0}".format(self.index))

    def _number(self):
        start = self.index
        if self._peek() in "+-":
            self.index += 1
        if not self._peek().isdigit():
            raise ValueError("无法识别的值，位置 {0}".format(start))
        while self._peek().isdigit():
            self.index += 1
        if self._peek() == ".":
            self.index += 1
            if not self._peek().isdigit():
                raise ValueError("小数格式无效")
            while self._peek().isdigit():
                self.index += 1
            return float(self.text[start:self.index])
        return int(self.text[start:self.index])


def parse_toml(text):
    return _Toml(text).parse()


def register_fns(manifest):
    names = []
    menus = manifest.get("headerMenus") or {}
    for groups in menus.values():
        for group in groups:
            for item in group.get("menuItems") or []:
                names.append(item["registerFn"])
    return names


class ExtensionAndPackagingTests(unittest.TestCase):
    def test_pyproject_fields(self):
        data = parse_toml(PYPROJECT.read_text(encoding="utf-8"))
        project = data["project"]
        self.assertEqual(project["name"], "pcb-doctor")
        self.assertEqual(project["version"], "0.7.1")
        self.assertEqual(project["requires-python"], ">=3.9")
        self.assertEqual(project["license"], "MIT")
        self.assertEqual(project["dependencies"], [])
        self.assertEqual(project["scripts"]["pcb-doctor"], "pcb_doctor.__main__:main")
        self.assertEqual(project["scripts"]["pcb-doctor-mcp"], "pcb_doctor.mcp_server:main")
        self.assertEqual(data["build-system"]["requires"], ["setuptools>=77.0.3"])
        self.assertEqual(data["build-system"]["build-backend"], "setuptools.build_meta")
        self.assertEqual(data["project"]["urls"]["Homepage"], GITHUB)
        self.assertEqual(data["project"]["urls"]["Repository"], GITHUB)
        include = data["tool"]["setuptools"]["packages"]["find"]["include"]
        self.assertIn("pcb_doctor*", include)
        self.assertIn("scripts*", include)
        self.assertIs(data["tool"]["setuptools"]["packages"]["find"]["namespaces"], True)
        with self.assertRaises(ValueError):
            parse_toml('name = "unterminated\n')

    def test_module_audit_fault_variant(self):
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "pcb_doctor", "audit", str(FAULT), "--connector", "J1"],
            cwd=str(ROOT),
            capture_output=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 1, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["healthScore"], 75)
        self.assertEqual(report["status"], "fail")

    def test_eext_package_contains_entry_logo_and_menus(self):
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / "pcb-doctor-ext.eext"
            proc = subprocess.run(
                [sys.executable, "-B", str(EXTENSION / "build_eext.py"), "--out", str(destination)],
                cwd=str(ROOT),
                capture_output=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(destination.is_file())
            with zipfile.ZipFile(destination) as archive:
                names = set(archive.namelist())
                self.assertIn("extension.json", names)
                self.assertIn("dist/index.js", names)
                viewer = archive.read("report.html").decode("utf-8")
                self.assertIn('sandbox="allow-scripts"', viewer)
                self.assertIn("pcb-doctor:report", viewer)
                self.assertIn("images/logo.png", names)
                png = archive.read("images/logo.png")
                self.assertTrue(png.startswith(PNG_MAGIC))
                manifest = json.loads(archive.read("extension.json"))
                source = archive.read("dist/index.js").decode("utf-8")
            self.assertEqual(manifest["name"], "pcb-doctor-ext")
            self.assertEqual(manifest["version"], "0.7.1")
            self.assertEqual(manifest["engines"]["eda"], ">=2.2.0")
            self.assertIn("orderCheck", register_fns(manifest))
            self.assertEqual(manifest["license"], "MIT")
            self.assertEqual(manifest["homepage"], GITHUB)
            for name in register_fns(manifest):
                self.assertIn("function {0}".format(name), source)
                self.assertIn("{0}: {0}".format(name), source)

    def test_node_quick_check_when_available(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("本机没有 node，跳过扩展脚本加载")
        syntax = subprocess.run(
            [node, "--check", str(EXTENSION / "dist" / "index.js")],
            capture_output=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(syntax.returncode, 0, syntax.stderr)
        script = r"""
const fs = require('fs');
const api = require(process.argv[1]);
const basis = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const fault = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const ok = api.quickCheck(basis);
const bad = api.quickCheck(fault);
if (ok.status !== 'pass' || (ok.blockingDesignators || []).length !== 0) {
  console.error(JSON.stringify(ok));
  process.exit(2);
}
if (bad.status !== 'fail' || (bad.blockingDesignators || []).indexOf('R2') < 0) {
  console.error(JSON.stringify(bad));
  process.exit(3);
}
if ((ok.scopeNote || '').indexOf('当前有效导出') < 0 || (bad.scopeNote || '').indexOf('CLI/MCP') < 0) {
  process.exit(4);
}
const saved = [];
const selected = [];
global.eda = {
  sch_ManufactureData: {
    getNetlistFile: async function () {
      return { size: 8, text: async function () { return JSON.stringify(basis.netlist); } };
    },
    getBomFile: async function () {
      return { size: basis.effectiveBom.length, text: async function () { return basis.effectiveBom; } };
    },
    getAssemblyVariantsConfigs: async function () {
      return [basis.variant];
    }
  },
  sys_Environment: {
    getEditorCurrentVersion: async function () { return basis.edaVersion; }
  },
  sys_Dialog: {
    showInformationMessage: function () {},
    showConfirmationMessage: function (content, title, okLabel, cancelLabel, callback) {
      if (callback) callback(false);
    }
  },
  sys_FileSystem: {
    saveFile: async function (file, name) { saved.push(name); }
  },
  sch_SelectControl: {
    doSelectPrimitives: async function (ids) { selected.push(ids); return true; }
  },
  dmt_Pcb: { getCurrentPcbInfo: async function () { return null; } },
  dmt_Project: { getCurrentProjectInfo: async function () { return { name: basis.project }; } },
  dmt_Schematic: { getCurrentSchematicInfo: async function () { return { name: basis.schematic }; } }
};
(async function () {
  const live = await api.quickAudit();
  if (live.status !== 'pass') {
    console.error(JSON.stringify(live));
    process.exit(5);
  }
  const about = api.about();
  if (about.indexOf('0.7.1') < 0 || about.indexOf('https://github.com/lsaac1208/pcb-doctor') < 0 || about.indexOf('#嘉立创EDA AI生态热身赛') < 0) {
    process.exit(6);
  }
  const exported = await api.exportSnapshot();
  if (exported.status !== 'pass' || saved.indexOf('pcb-doctor-snapshot.json') < 0) {
    console.error(JSON.stringify(exported));
    process.exit(7);
  }
  if (!exported.snapshot || exported.snapshot.schema !== 'pcb-doctor/easyeda-assembly/v1') process.exit(8);
  global.eda.sch_ManufactureData.getNetlistFile = async function () {
    return { size: 8, text: async function () { return JSON.stringify(fault.netlist); } };
  };
  global.eda.sch_ManufactureData.getBomFile = async function () {
    return { size: fault.basisBom.length + fault.effectiveBom.length, text: async function () { return fault.effectiveBom; } };
  };
  const blocked = api.quickCheck({
    netlist: fault.netlist,
    basisBom: fault.basisBom,
    effectiveBom: fault.effectiveBom
  });
  if (blocked.blockingDesignators.indexOf('R2') < 0) process.exit(3);
  const bomLines = basis.effectiveBom.trimEnd().split(/\r?\n/);
  const ghostBom = bomLines.concat([bomLines[1].replace(/\bJ1\b/, 'Z99')]).join('\n') + '\n';
  const ghosted = api.quickCheck({
    netlist: basis.netlist,
    basisBom: ghostBom,
    effectiveBom: ghostBom
  });
  if (ghosted.status !== 'fail' || ghosted.blockingDesignators.indexOf('Z99') < 0) {
    console.error(JSON.stringify(ghosted));
    process.exit(10);
  }
  console.log(JSON.stringify({
    ok: ok.status,
    bad: bad.status,
    blocked: bad.blockingDesignators,
    ghostBlocked: ghosted.blockingDesignators,
    live: live.status,
    saved: saved
  }));
})().catch(function (error) {
  console.error(error && error.stack ? error.stack : String(error));
  process.exit(9);
});
"""
        proc = subprocess.run(
            [node, "-e", script, str(EXTENSION / "dist" / "index.js"), str(BASIS), str(FAULT)],
            cwd=str(ROOT),
            capture_output=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["ok"], "pass")
        self.assertEqual(payload["bad"], "fail")
        self.assertIn("R2", payload["blocked"])

    @unittest.skipUnless(shutil.which("node"), "Node is required for the extension")
    def test_host_bridge_config_highlight_and_offline_fallback(self):
        script = r"""
const assert = require('assert').strict;
const api = require(process.argv[1]);
const fault = require(process.argv[2]);
const dialogs = [], selections = [], requests = [];
let ready, displayed, tokenPrompt;
const storage = {pcbDoctorBridgeUrl: 'http://127.0.0.1:18765', pcbDoctorBridgeToken: 'desktop'};
global.eda = {
  sys_Storage: {getExtensionUserConfig: key => storage[key]},
  sys_ClientUrl: {request: async (url, method, data, options) => {
    requests.push({url, method, data, options});
    return {ok: true, json: async () => ({
      schema: 'pcb-doctor/report/v2', status: 'fail', healthScore: 75, orderVerified: false,
      missingStages: ['gerber'], checks: [], blockingDesignators: ['R2'], htmlReport: '<p>test</p>'
    })};
  }},
  sys_IFrame: {openIFrame: async path => { assert.equal(path, '/report.html'); ready(true); return true; }},
  sys_MessageBus: {
    subscribeOnce: (topic, fn) => { if (topic === 'pcb-doctor:ready') ready = fn; },
    publish: (topic, html) => { if (topic === 'pcb-doctor:report') displayed = html; }
  },
  sys_Dialog: {
    showInformationMessage: text => dialogs.push(text),
    showInputDialog: (...args) => { tokenPrompt = args.pop(); }
  },
  pcb_PrimitiveComponent: {getAll: async () => [
    {getState_Designator: () => 'R2', getState_PrimitiveId: () => 'pcb-2'},
    {designator: 'R1', primitiveId: 'pcb-1'}
  ]},
  pcb_SelectControl: {doSelectPrimitives: async ids => selections.push(['pcb', ids])},
  sch_SelectControl: {doSelectPrimitives: async ids => selections.push(['sch', ids])},
  dmt_Pcb: {getCurrentPcbInfo: async () => ({uuid: 'active'})}
};
(async () => {
  const connected = await api.quickAudit(fault);
  assert.equal(connected.highlightTarget, 'pcb');
  assert.deepEqual(selections.pop(), ['pcb', ['pcb-2']]);
  assert.equal(displayed, '<p>test</p>');
  const request = requests.pop();
  assert.equal(request.method, 'POST');
  assert.equal(request.url, storage.pcbDoctorBridgeUrl + '/v1/audit');
  assert.equal(request.options.headers.Authorization, 'Bearer desktop');
  assert.equal(request.options.redirect, 'error');
  assert(!request.data.includes('desktop'));
  assert(dialogs.pop().includes('本机 Python'));
  api.about();
  tokenPrompt('session-secret');
  eda.dmt_Pcb.getCurrentPcbInfo = async () => null;
  const sch = await api.quickAudit({evidence: fault});
  assert.equal(sch.highlightTarget, 'sch');
  assert.equal(selections.pop()[0], 'sch');
  assert.equal(requests.pop().options.headers.Authorization, 'Bearer session-secret');
  const bad = await api.quickAudit({...fault, bridgeUrl: 'http://localhost.evil:18765'});
  assert.equal(requests.length, 0);
  eda.sys_ClientUrl.request = async () => { throw new Error('offline'); };
  const offline = await api.quickAudit(fault);
  const order = await api.orderCheck({evidence: fault, orderBom: 'bad', cplText: 'bad'});
  for (const report of [bad, offline, order]) {
    assert.equal(report.kernelSource, 'extension-offline-subset');
    assert.equal(report.orderVerified, false);
    assert.equal(report.partialRules, true);
    assert(report.warning.includes('pre-order --require-full'));
    const text = dialogs.pop();
    assert(text.includes('pcb-doctor serve') && text.includes('PCB / Gerber'));
  }
  delete global.eda;
  assert.equal((await api.selectBlocking(offline)).highlightTarget, 'none-api-unavailable');
  global.fetch = () => new Promise(() => {});
  const timedOut = await api.quickAudit({...fault, bridgeEnabled: true});
  assert.equal(timedOut.kernelSource, 'extension-offline-subset');
  assert.equal(timedOut.bridgeFailed, true);
  assert(timedOut.bridgeError);
  const cleanFailedBridge = await api.quickAudit({
    netlist: {version: '2.0.0', components: {}},
    basisBom: 'Designator,Value,Footprint,Supplier Part,Quantity\n',
    bridgeEnabled: true,
    bridgeTimeoutMs: 50
  });
  assert.equal(cleanFailedBridge.bridgeFailed, true);
  assert.equal(cleanFailedBridge.status, 'unknown');
})().catch(error => { console.error(error); process.exit(1); });
"""
        proc = subprocess.run(["node", "-e", script, str(EXTENSION / "dist/index.js"), str(FAULT)],
                              cwd=ROOT, capture_output=True, encoding="utf-8", timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_node_check_order_mixup_demo_board(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("本机没有 node，跳过发单混包脚本")
        demo = ROOT / "examples" / "demo-board"
        script = r"""
const fs = require('fs');
const api = require(process.argv[1]);
const root = process.argv[2];
function load(name) {
  return JSON.parse(fs.readFileSync(root + '/' + name, 'utf8'));
}
const basis = load('basis.json');
const dnp = load('r2-dnp.json');
const orderBasis = fs.readFileSync(root + '/bom-basis.csv');
const cpl = fs.readFileSync(root + '/cpl-basis-utf16.csv');
const healthy = api.checkOrderMixup({
  netlist: basis.netlist,
  basisBom: basis.basisBom,
  effectiveBom: basis.effectiveBom,
  orderBom: orderBasis,
  cplText: cpl,
  omittedRefs: basis.omittedRefs
});
if (healthy.classification !== 'target' || healthy.status !== 'pass' || healthy.blockingDesignators.length !== 0) {
  console.error(JSON.stringify(healthy));
  process.exit(2);
}
const commaBom = fs.readFileSync(root + '/bom-basis.csv', 'utf8').replace(/^\uFEFF/, '').split(/\r?\n/).filter(Boolean).map(function (line) {
  return line.split('\t').map(function (cell) {
    return /[",\n]/.test(cell) ? '"' + cell.replace(/"/g, '""') + '"' : cell;
  }).join(',');
}).join('\n') + '\n';
const commaHealthy = api.checkOrderMixup({
  netlist: basis.netlist,
  basisBom: basis.basisBom,
  effectiveBom: basis.effectiveBom,
  orderBom: commaBom,
  cplText: cpl,
  omittedRefs: basis.omittedRefs
});
if (commaHealthy.classification !== 'target' || commaHealthy.status !== 'pass') {
  console.error(JSON.stringify(commaHealthy));
  process.exit(3);
}
const mixed = api.checkOrderMixup({
  netlist: dnp.netlist,
  basisBom: dnp.basisBom,
  effectiveBom: dnp.effectiveBom,
  orderBom: orderBasis,
  cplText: cpl,
  omittedRefs: dnp.omittedRefs
});
if (mixed.classification !== 'mixed' || mixed.status !== 'fail' || mixed.blockingDesignators.indexOf('R2') < 0) {
  console.error(JSON.stringify(mixed));
  process.exit(4);
}
const broken = api.checkOrderMixup({
  netlist: basis.netlist,
  basisBom: basis.basisBom,
  effectiveBom: basis.effectiveBom,
  orderBom: 'not,a,bom\n',
  cplText: cpl,
  omittedRefs: basis.omittedRefs
});
if (broken.classification !== 'unknown' || broken.status !== 'unknown') {
  console.error(JSON.stringify(broken));
  process.exit(5);
}
const selected = [];
global.eda = {
  sys_Dialog: { showInformationMessage: function () {} },
  sch_SelectControl: {
    doSelectPrimitives: async function (ids) {
      selected.push(ids);
      return true;
    }
  }
};
(async function () {
  const guided = await api.orderCheck();
  delete global.eda;
  if (guided.classification !== 'unknown' || (guided.message || '').indexOf('导出取证快照') < 0 || (guided.message || '').indexOf('MCP') < 0) {
    console.error(JSON.stringify(guided));
    process.exit(6);
  }
  global.eda = {
    sys_Dialog: { showInformationMessage: function () {} },
    sch_SelectControl: {
      doSelectPrimitives: async function (ids) {
        selected.push(ids);
        return true;
      }
    }
  };
  const highlighted = await api.orderCheck({
    netlist: dnp.netlist,
    basisBom: dnp.basisBom,
    effectiveBom: dnp.effectiveBom,
    orderBom: orderBasis,
    cplText: cpl,
    omittedRefs: dnp.omittedRefs
  });
  if (highlighted.classification !== 'mixed' || highlighted.blockingDesignators.indexOf('R2') < 0) {
    console.error(JSON.stringify(highlighted));
    process.exit(7);
  }
  if (!highlighted.blockingPrimitiveIds.length || !selected.length) {
    console.error(JSON.stringify({ highlighted: highlighted, selected: selected }));
    process.exit(8);
  }
  console.log(JSON.stringify({
    healthy: healthy.classification,
    mixed: mixed.classification,
    blocked: mixed.blockingDesignators,
    highlighted: highlighted.blockingPrimitiveIds.length
  }));
})().catch(function (error) {
  console.error(error && error.stack ? error.stack : String(error));
  process.exit(9);
});
"""
        proc = subprocess.run(
            [node, "-e", script, str(EXTENSION / "dist" / "index.js"), str(demo)],
            cwd=str(ROOT),
            capture_output=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["healthy"], "target")
        self.assertEqual(payload["mixed"], "mixed")
        self.assertIn("R2", payload["blocked"])


if __name__ == "__main__":
    unittest.main()
