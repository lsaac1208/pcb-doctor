/**
 * PCB Doctor EasyEDA Pro extension entry.
 *
 * UMD/CommonJS, no bundler. EasyEDA Pro reads `edaEsbuildExportName`.
 * Node can `require()` this file and call `quickCheck(evidence)`.
 *
 * Host actions delegate to the opt-in local Python kernel. The pure JS
 * helpers remain available as a clearly marked offline subset.
 */
(function (root, factory) {
  var api = factory();
  if (typeof module === 'object' && module) {
    module.exports = api;
  }
  if (root) {
    root.edaEsbuildExportName = api;
    root.pcbDoctorExtension = api;
  }
}(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  var VERSION = '0.7.1';
  var SCHEMA = 'pcb-doctor/easyeda-assembly/v1';
  var HOMEPAGE = 'https://github.com/lsaac1208/pcb-doctor';
  var TOPIC = '#嘉立创EDA AI生态热身赛';
  var RD_OHMS = 5100;
  var SCOPE_NOTE = '界面内快速体检检查当前有效导出状态（原理图 .enet 与默认装配 BOM）。变体 .evar 深度交叉与隔离修复请使用导出快照 + CLI/MCP。';
  var DEFAULT_BRIDGE = 'http://127.0.0.1:18765';
  var sessionBridge;
  var OFFLINE_WARNING = '内核来源：扩展离线子集 · 订单未核验。请启动 pcb-doctor serve 并在「关于」中连接，或运行 CLI pre-order --require-full 补查其余至少 6 类规则及 PCB / Gerber 绑定。';
  var POWER_PIN = /^(?:V_?(?:DD[A-Z0-9_]*|CC[A-Z0-9_]*|IN[0-9]*|BUS|BAT)|\+?\d+(?:V\d+|(?:\.\d+)?V))$/;
  var GROUND_PIN = /^(?:[ADP]?GND|VSS[A-Z0-9]*)(?:[0-9]+)?$/;
  var BOM_FIELDS = ['Value', 'Footprint', 'Manufacturer Part', 'Supplier Part'];

  function hostEda() {
    if (typeof eda !== 'undefined') return eda;
    var scope = typeof globalThis !== 'undefined' ? globalThis : null;
    if (scope && scope.eda) return scope.eda;
    return null;
  }

  function asText(value) {
    return value == null ? '' : String(value);
  }

  function indexComponents(netlist) {
    var components = Object.create(null);
    var order = [];
    var source = netlist && netlist.components;
    if (!source || typeof source !== 'object') {
      throw new Error('原理图网表缺少 components。');
    }
    var ids = Object.keys(source);
    for (var i = 0; i < ids.length; i++) {
      var id = ids[i];
      var component = source[id];
      var props = component && component.props;
      var ref = props && props.Designator;
      if (!ref) continue;
      if (typeof ref !== 'string' || Object.prototype.hasOwnProperty.call(components, ref)) {
        throw new Error('网表位号无效或重复：' + ref);
      }
      var pinMap = component.pinInfoMap || {};
      var pinIds = Object.keys(pinMap);
      for (var p = 0; p < pinIds.length; p++) {
        var pin = pinMap[pinIds[p]];
        if (!pin || typeof pin.name !== 'string' || typeof pin.number !== 'string' || typeof pin.net !== 'string') {
          throw new Error(ref + ' 的引脚名称、编号或网络无效');
        }
      }
      components[ref] = { id: id, component: component, props: props };
      order.push(ref);
    }
    order.sort();
    return { byRef: components, order: order };
  }

  function pinList(record) {
    var pinMap = record.component.pinInfoMap || {};
    var pins = [];
    var ids = Object.keys(pinMap);
    for (var i = 0; i < ids.length; i++) pins.push(pinMap[ids[i]]);
    pins.sort(function (left, right) {
      if (left.number < right.number) return -1;
      if (left.number > right.number) return 1;
      if (left.name < right.name) return -1;
      if (left.name > right.name) return 1;
      if (left.net < right.net) return -1;
      if (left.net > right.net) return 1;
      return 0;
    });
    return pins;
  }

  function splitCsvLine(line, delimiter) {
    var cells = [];
    var current = '';
    var quoted = false;
    for (var i = 0; i < line.length; i++) {
      var ch = line.charAt(i);
      if (quoted) {
        if (ch === '"') {
          if (line.charAt(i + 1) === '"') {
            current += '"';
            i += 1;
          } else {
            quoted = false;
            if (i + 1 < line.length && line.charAt(i + 1) !== delimiter) return [];
          }
        } else {
          current += ch;
        }
      } else if (ch === '"') {
        if (current) return [];
        quoted = true;
      } else if (ch === delimiter) {
        cells.push(current);
        current = '';
      } else {
        current += ch;
      }
    }
    if (quoted) return [];
    cells.push(current);
    return cells;
  }

  function parseBom(raw) {
    if (typeof raw !== 'string') return { error: '缺少 BOM 导出证据' };
    if (raw.charCodeAt(0) === 0xfeff) raw = raw.slice(1);
    if (!raw.replace(/\s/g, '')) return { error: '缺少 BOM 导出证据' };
    var lines = raw.split(/\r?\n/);
    var body = [];
    for (var i = 0; i < lines.length; i++) {
      if (lines[i].replace(/\s/g, '')) body.push(lines[i]);
    }
    if (!body.length) return { error: '缺少 BOM 导出证据' };
    var delimiter = body[0].indexOf('\t') >= 0 ? '\t' : ',';
    var header = splitCsvLine(body[0], delimiter);
    var columns = Object.create(null);
    var seen = Object.create(null);
    for (var c = 0; c < header.length; c++) {
      var title = header[c].trim().toLowerCase();
      if (!title || seen[title]) return { error: 'BOM 列名缺失或重复' };
      seen[title] = true;
      columns[header[c]] = c;
    }
    var required = ['Designator', 'Quantity'].concat(BOM_FIELDS);
    for (var r = 0; r < required.length; r++) {
      if (!Object.prototype.hasOwnProperty.call(columns, required[r])) {
        return { error: 'BOM 缺少位号、数量或器件标识列' };
      }
    }
    var items = Object.create(null);
    var usedRefs = Object.create(null);
    for (var rowIndex = 1; rowIndex < body.length; rowIndex++) {
      var cells = splitCsvLine(body[rowIndex], delimiter);
      if (cells.length !== header.length) return { error: 'BOM 行缺少必需字段或列数与表头不匹配' };
      var designator = cells[columns.Designator];
      var quantityText = cells[columns.Quantity] == null ? '' : String(cells[columns.Quantity]).replace(/^\s+|\s+$/g, '');
      if (designator == null) return { error: 'BOM 行缺少必需字段或列数与表头不匹配' };
      if (!/^\d+$/.test(quantityText)) return { error: 'BOM 行的数量必须是整数' };
      var refs = designator.split(',');
      for (var n = 0; n < refs.length; n++) refs[n] = refs[n].replace(/^\s+|\s+$/g, '');
      var quantity = parseInt(quantityText, 10);
      if (!refs.length || refs.indexOf('') >= 0 || quantity <= 0 || quantity !== refs.length) {
        return { error: 'BOM 行的位号和数量不一致' };
      }
      var fields = {};
      for (var f = 0; f < BOM_FIELDS.length; f++) {
        var name = BOM_FIELDS[f];
        fields[name] = String(cells[columns[name]] == null ? '' : cells[columns[name]]).replace(/^\s+|\s+$/g, '');
      }
      for (var refIndex = 0; refIndex < refs.length; refIndex++) {
        var ref = refs[refIndex];
        if (!/^[A-Za-z][A-Za-z0-9_-]*$/.test(ref)) return { error: 'BOM 位号无效' };
        if (usedRefs[ref.toLowerCase()]) return { error: 'BOM 位号重复：' + ref };
        usedRefs[ref.toLowerCase()] = true;
        items[ref] = fields;
      }
    }
    if (!Object.keys(items).length) return { error: 'BOM 没有任何可核验的装配项' };
    return { items: items };
  }

  function resistorOhms(value) {
    var compact = asText(value).replace(/\s+/g, '');
    var marking = compact.match(/^(\d+)([rRkK])(\d*)$/);
    if (marking) {
      var fraction = marking[3] || '0';
      var scale = Math.pow(10, fraction.length);
      var base = parseInt(marking[1], 10) * scale + parseInt(fraction, 10);
      var multiplier = marking[2].toLowerCase() === 'k' ? 1000 : 1;
      return (base * multiplier) / scale;
    }
    var match = compact.match(/^(\d+)(?:\.(\d+))?([kK])?(?:Ω|ω|Ω|ohm|ohms)?$/i);
    if (!match) return null;
    var decimals = match[2] || '';
    var decimalScale = decimals ? Math.pow(10, decimals.length) : 1;
    var scaled = parseInt(match[1], 10) * decimalScale + (decimals ? parseInt(decimals, 10) : 0);
    var kilo = match[3] ? 1000 : 1;
    return (scaled * kilo) / decimalScale;
  }

  function between(indexed, prefix) {
    var groups = {};
    var refs = indexed.order;
    var pattern = new RegExp('^' + prefix + '\\d+[A-Z0-9]*$');
    for (var i = 0; i < refs.length; i++) {
      var ref = refs[i];
      if (!pattern.test(ref)) continue;
      var pins = pinList(indexed.byRef[ref]);
      if (pins.length !== 2) continue;
      var nets = [pins[0].net, pins[1].net].sort();
      var key = nets[0] + '\n' + nets[1];
      if (!groups[key]) groups[key] = [];
      groups[key].push(ref);
    }
    return groups;
  }

  function groupKey(left, right) {
    var nets = [left, right].sort();
    return nets[0] + '\n' + nets[1];
  }

  function bomFields(props) {
    return {
      Footprint: asText(props.FootprintName).replace(/^\s+|\s+$/g, ''),
      Value: asText(props.Value).replace(/^\s+|\s+$/g, ''),
      'Manufacturer Part': asText(props['Manufacturer Part']).trim(),
      'Supplier Part': asText(props['Supplier Part']).replace(/^\s+|\s+$/g, '')
    };
  }

  function finding(ruleId, id, title, status, message, severity, target) {
    return {
      id: id,
      ruleId: ruleId,
      title: title,
      status: status,
      severity: severity || 'critical',
      message: message,
      target: target || {}
    };
  }

  function connectorRefs(indexed, requested) {
    if (requested) return [requested];
    var found = [];
    var refs = indexed.order;
    for (var i = 0; i < refs.length; i++) {
      var ref = refs[i];
      var record = indexed.byRef[ref];
      var connectorType = asText(record.props['Connector Type']);
      var names = {};
      var pins = pinList(record);
      for (var p = 0; p < pins.length; p++) names[pins[p].name.toUpperCase()] = true;
      var typed = /^(?:USB[ -]?C|(?:USB[ -]?)?TYPE[ -]?C)$/i.test(connectorType);
      var named = /^(?:J|CN|USB|P)/.test(ref) && names.CC1 && names.CC2;
      if (typed || named) found.push(ref);
    }
    return found;
  }

  function ccNetwork(indexed, effective, ground) {
    var graph = Object.create(null);
    var supply = Object.create(null);
    indexed.order.forEach(function (ref) {
      if (!effective[ref]) return;
      var part = indexed.byRef[ref];
      var pins = pinList(part);
      pins.forEach(function (pin) {
        if (/^(?:VBUS(?:[_-]?\d+)?|VCC|VDD|VDDIO)$/i.test(pin.name)) supply[pin.net] = true;
      });
      if (!/^R\d+[A-Z0-9]*$/.test(ref) || pins.length !== 2 || !pins[0].net || !pins[1].net) return;
      var row = effective[ref];
      var zero = resistorOhms(row.Value) === 0;
      if (!row.Value && !part.props.Value && samePart(row, bomFields(part.props))) {
        var label = asText(part.props['LCSC Part Name']);
        var values = label.match(/\d+(?:\.\d+)?\s*[kK]?[ΩΩ]/g) || [];
        zero = values.length === 1 && resistorOhms(values[0]) === 0;
      }
      if (!zero) return;
      pins.forEach(function (pin, i) {
        if (!graph[pin.net]) graph[pin.net] = [];
        graph[pin.net].push(pins[1 - i].net);
      });
    });
    return function (start, other) {
      var pending = [start];
      var seen = Object.create(null);
      for (var i = 0; i < pending.length; i++) {
        var net = pending[i];
        if (seen[net]) continue;
        seen[net] = true;
        var label = net.toUpperCase();
        if (net === other || net === ground || supply[net] || GROUND_PIN.test(label) ||
            POWER_PIN.test(label.split(/[_/-]/)[0]) ||
            /^(?:[ADPI]?V_?(?:DD|CC|OUT|IN|BUS|BAT)[A-Z0-9]*(?:[_-][A-Z0-9]+)*|(?:LDO|REG|BUCK|BOOST|PMIC)[_-]?OUT(?:[_-][A-Z0-9]+)*)$/.test(label)) return true;
        (graph[net] || []).forEach(function (next) { pending.push(next); });
      }
      return false;
    };
  }

  function usbChecks(indexed, basis, effective, connector, ground) {
    var checks = [];
    var resistors = between(indexed, 'R');
    var connectors = connectorRefs(indexed, connector);
    var shorted = ccNetwork(indexed, effective, ground);
    for (var i = 0; i < connectors.length; i++) {
      var ref = connectors[i];
      var record = indexed.byRef[ref];
      if (!record || !Object.prototype.hasOwnProperty.call(effective, ref)) {
        checks.push(finding('R-USBC-CC', 'USBC-' + ref, 'USB-C 受电接口', 'unknown',
          '网表或当前导出 BOM 缺少受电接口 ' + ref + '。', 'critical',
          { designator: ref, primitiveId: record ? record.id : '' }));
        continue;
      }
      var pins = pinList(record);
      var cc = [];
      var roles = ['CC1', 'CC2'];
      for (var roleIndex = 0; roleIndex < roles.length; roleIndex++) {
        var matches = [];
        for (var p = 0; p < pins.length; p++) {
          if (pins[p].name.toUpperCase() === roles[roleIndex]) matches.push(pins[p]);
        }
        cc.push(matches);
      }
      if (cc[0].length !== 1 || cc[1].length !== 1 || cc[0][0].number === cc[1][0].number) {
        checks.push(finding('R-USBC-CC', 'USBC-' + ref, 'USB-C CC 引脚识别', 'unknown',
          '无法在 ' + ref + ' 上唯一识别 CC1 和 CC2。', 'critical',
          { designator: ref, primitiveId: record.id }));
        continue;
      }
      var grounded = false;
      for (var g = 0; g < pins.length; g++) {
        if (pins[g].name.toUpperCase() === 'GND' && pins[g].net === ground) grounded = true;
      }
      for (var pinIndex = 0; pinIndex < cc.length; pinIndex++) {
        var pin = cc[pinIndex][0];
        var role = pin.name.toUpperCase();
        var identifier = ref === 'J1' ? 'USBC-CC-' + pin.number : 'USBC-CC-' + ref + '-' + pin.number;
        var target = { designator: ref, pin: ref + '.' + pin.number, net: pin.net, primitiveId: record.id };
        var title = ref + ' ' + role + ' 独立下拉';
        var all = resistors[groupKey(pin.net, ground)] || [];
        var fitted = [];
        for (var a = 0; a < all.length; a++) {
          if (Object.prototype.hasOwnProperty.call(effective, all[a])) fitted.push(all[a]);
        }
        var candidates = fitted.length ? fitted : all;
        var status;
        var message;
        if (!pin.net || shorted(pin.net, cc[1 - pinIndex][0].net)) {
          status = 'fail';
          message = role + ' 未接独立网络，可能悬空或与电源、地、另一 CC 导通。';
        } else if (!grounded) {
          status = 'unknown';
          message = '接口的 GND 引脚无法与 ' + ground + ' 对应。';
        } else if (candidates.length !== 1) {
          status = 'fail';
          message = role + ' 对地找到 ' + candidates.length + ' 个分立电阻，需要一个独立下拉。';
        } else {
          var resistor = candidates[0];
          var resistorRecord = indexed.byRef[resistor];
          target = {
            designator: resistor,
            pin: ref + '.' + pin.number,
            net: pin.net,
            primitiveId: resistorRecord ? resistorRecord.id : record.id,
            connector: ref
          };
          var part = effective[resistor] || basis[resistor] || {};
          var netFields = bomFields(resistorRecord ? resistorRecord.props : {});
          var partValue = resistorOhms(part.Value);
          var netValue = resistorOhms(netFields.Value);
          var supplier = part['Supplier Part'] || '';
          if (!Object.prototype.hasOwnProperty.call(basis, resistor)) {
            status = 'unknown';
            message = '基础 BOM 缺少下拉电阻 ' + resistor + '。';
          } else if (!Object.prototype.hasOwnProperty.call(effective, resistor)) {
            status = 'fail';
            message = resistor + ' 未出现在当前导出的装配 BOM，' + role + ' 下拉无法装配。';
          } else if (partValue == null || netValue == null || !supplier) {
            status = 'unknown';
            message = resistor + ' 的阻值或料号缺少可核验的记录。';
          } else if (partValue !== netValue || supplier !== netFields['Supplier Part'] ||
                     part['Manufacturer Part'] !== netFields['Manufacturer Part']) {
            status = 'fail';
            message = resistor + ' 的阻值或料号与网表不一致。';
          } else if (partValue !== RD_OHMS) {
            status = 'fail';
            message = resistor + ' 的下拉标称值应为 5.1 kΩ。';
          } else {
            status = 'pass';
            message = '已装配独立的 5.1 kΩ 下拉电阻 ' + resistor + '。';
          }
        }
        checks.push(finding('R-USBC-CC', identifier, title, status, message, 'critical', target));
      }
    }
    return checks;
  }

  function powerChecks(indexed, effective, ground) {
    var checks = [];
    var capacitors = between(indexed, 'C');
    var refs = indexed.order;
    for (var i = 0; i < refs.length; i++) {
      var ref = refs[i];
      if (ref.charAt(0) !== 'U') continue;
      var record = indexed.byRef[ref];
      var pins = pinList(record);
      var grounds = [];
      var names = {};
      for (var p = 0; p < pins.length; p++) {
        var chunks = pins[p].name.toUpperCase().split('/');
        for (var c = 0; c < chunks.length; c++) {
          if (GROUND_PIN.test(chunks[c])) grounds.push(pins[p]);
          names[chunks[c]] = true;
        }
      }
      var supplies = [];
      for (var s = 0; s < pins.length; s++) {
        var supplyChunks = pins[s].name.toUpperCase().split('/');
        var isSupply = false;
        for (var k = 0; k < supplyChunks.length; k++) {
          if (POWER_PIN.test(supplyChunks[k]) || (supplyChunks[k] === 'VOUT' && names.VIN)) isSupply = true;
        }
        if (isSupply) supplies.push(pins[s]);
      }
      if (!grounds.length || !supplies.length) continue;
      var grounded = false;
      for (var g = 0; g < grounds.length; g++) {
        if (grounds[g].net === ground) grounded = true;
      }
      var rails = {};
      var railOrder = [];
      for (var railIndex = 0; railIndex < supplies.length; railIndex++) {
        var supply = supplies[railIndex];
        if (!Object.prototype.hasOwnProperty.call(rails, supply.net)) {
          rails[supply.net] = supply;
          railOrder.push(supply.net);
        }
      }
      for (var netIndex = 0; netIndex < railOrder.length; netIndex++) {
        var pin = rails[railOrder[netIndex]];
        var candidates = pin.net && pin.net !== ground ? (capacitors[groupKey(pin.net, ground)] || []) : [];
        var fitted = [];
        for (var f = 0; f < candidates.length; f++) {
          if (Object.prototype.hasOwnProperty.call(effective, candidates[f])) fitted.push(candidates[f]);
        }
        var status;
        var message;
        var target = { designator: ref, pin: ref + '.' + pin.number, net: pin.net, primitiveId: record.id };
        if (!grounded) {
          status = 'unknown';
          message = ref + ' 的地引脚无法与 ' + ground + ' 对应。';
        } else if (!pin.net || pin.net === ground) {
          status = 'fail';
          message = ref + ' 电源引脚 ' + pin.number + ' 悬空或接地。';
        } else if (!fitted.length) {
          status = 'fail';
          message = ref + ' 的 ' + pin.net + ' 供电轨没有装配对地去耦电容。';
          if (candidates.length === 1) {
            var missing = indexed.byRef[candidates[0]];
            target.designator = candidates[0];
            target.primitiveId = missing ? missing.id : record.id;
            message = ref + ' 的 ' + pin.net + ' 供电轨缺少装配去耦，电容 ' + candidates[0] + ' 未出现在当前导出 BOM。';
          }
        } else {
          status = 'pass';
          message = pin.net + ' 与 ' + ground + ' 之间已装配 ' + fitted.join(', ') + '。';
        }
        checks.push(finding('R-PWR-DECOUP', 'PWR-DECOUP-' + ref + '-' + pin.number, ref + ' 电源去耦',
          status, message, 'critical', target));
      }
    }
    return checks;
  }

  function bomChecks(indexed, basis, effective) {
    var checks = [];
    var refs = indexed.order.slice();
    for (var i = 0; i < refs.length; i++) {
      var ref = refs[i];
      var record = indexed.byRef[ref];
      var props = record.props;
      var fields = bomFields(props);
      var messages = [];
      if (props['Convert to PCB'] !== 'yes' || props['Add into BOM'] !== 'yes') {
        if (!basis[ref] && !effective[ref]) continue;
        messages.push('网表装配标志与 BOM 冲突');
      }
      if (!Object.prototype.hasOwnProperty.call(basis, ref)) messages.push('基础 BOM 缺少该位号');
      if (!Object.prototype.hasOwnProperty.call(effective, ref)) messages.push('当前导出 BOM 缺少该位号');
      var sources = [['basisBom', basis], ['effectiveBom', effective]];
      for (var s = 0; s < sources.length; s++) {
        var bom = sources[s][1];
        if (!Object.prototype.hasOwnProperty.call(bom, ref)) continue;
        var drifted = [];
        var names = BOM_FIELDS;
        for (var n = 0; n < names.length; n++) {
          if (bom[ref][names[n]] !== fields[names[n]]) drifted.push(names[n]);
        }
        if (drifted.length) {
          messages.push((sources[s][0] === 'basisBom' ? '基础' : '当前导出') + ' BOM 的 ' + drifted.join('、') + ' 与网表不一致');
        }
      }
      var supplierEntries = [fields['Supplier Part']];
      if (basis[ref]) supplierEntries.push(basis[ref]['Supplier Part']);
      if (effective[ref]) supplierEntries.push(effective[ref]['Supplier Part']);
      var missingPart = false;
      for (var e = 0; e < supplierEntries.length; e++) {
        if (!/^C\d+$/.test(supplierEntries[e] || '')) missingPart = true;
      }
      if (missingPart) messages.push('料号不是有效的立创 C 编号');
      checks.push(finding('R-BOM-SYNC', 'BOM-SYNC-' + ref, ref + ' BOM 一致性',
        messages.length ? 'fail' : 'pass',
        messages.length ? messages.join('；') + '。' : '位号、封装、取值和料号与当前导出一致。',
        'warning',
        { designator: ref, primitiveId: record.id }));
    }
    var ghostMap = {};
    var bomSources = [basis, effective];
    for (var b = 0; b < bomSources.length; b++) {
      var keys = Object.keys(bomSources[b] || {});
      for (var k = 0; k < keys.length; k++) {
        var bomRef = keys[k];
        if (!Object.prototype.hasOwnProperty.call(indexed.byRef, bomRef)) {
          ghostMap[bomRef] = true;
        }
      }
    }
    var ghosts = Object.keys(ghostMap).sort();
    for (var g = 0; g < ghosts.length; g++) {
      checks.push(finding('R-BOM-SYNC', 'BOM-SYNC-' + ghosts[g], ghosts[g] + ' BOM 一致性',
        'fail', 'BOM 位号在网表中不存在。', 'warning',
        { designator: ghosts[g], primitiveId: '' }));
    }
    return checks;
  }

  function summarize(checks, errorMessage) {
    if (errorMessage) {
      checks = [finding('R-BOM-SYNC', 'QUICK-EVIDENCE', '快速体检证据', 'unknown', errorMessage, 'critical', {})];
    }
    var passed = 0;
    var failed = 0;
    var unknown = 0;
    var critical = 0;
    var warnings = 0;
    var blocking = [];
    var primitiveIds = [];
    var seenRef = {};
    var seenId = {};
    for (var i = 0; i < checks.length; i++) {
      var item = checks[i];
      if (item.status === 'pass') passed += 1;
      else if (item.status === 'fail') failed += 1;
      else unknown += 1;
      if (item.status === 'fail' && item.severity === 'warning') warnings += 1;
      if (item.status === 'fail' && item.severity !== 'warning') critical += 1;
      if (item.status === 'fail') {
        var designator = item.target && item.target.designator;
        var primitiveId = item.target && item.target.primitiveId;
        if (designator && !seenRef[designator]) {
          seenRef[designator] = true;
          blocking.push(designator);
        }
        if (primitiveId && !seenId[primitiveId]) {
          seenId[primitiveId] = true;
          primitiveIds.push(primitiveId);
        }
      }
    }
    blocking.sort();
    var status = unknown ? 'unknown' : failed ? 'fail' : 'pass';
    return {
      schema: 'pcb-doctor/quick-audit/v1',
      version: VERSION,
      status: status,
      healthScore: Math.max(0, 100 - 25 * critical - 10 * warnings - 15 * unknown),
      summary: {
        totalChecks: checks.length,
        passed: passed,
        failed: failed,
        unknown: unknown,
        criticalFailures: critical,
        warnings: warnings
      },
      checks: checks,
      blockingDesignators: blocking,
      blockingPrimitiveIds: primitiveIds,
      scopeNote: SCOPE_NOTE
    };
  }

  function quickCheck(evidence, options) {
    options = options || {};
    try {
      if (!evidence || typeof evidence !== 'object') return summarize([], '证据不是对象');
      var netlist = evidence.netlist && evidence.netlist.components ? evidence.netlist : null;
      if (!netlist && evidence.components && evidence.version) netlist = evidence;
      if (!netlist || netlist.version !== '2.0.0') return summarize([], '证据或嘉立创原理图网表格式不受支持。');
      var effectiveRaw = evidence.effectiveBom != null ? evidence.effectiveBom : evidence.bom;
      var basisRaw = evidence.basisBom != null ? evidence.basisBom : effectiveRaw;
      var basisParsed = parseBom(basisRaw);
      var effectiveParsed = basisRaw === effectiveRaw ? basisParsed : parseBom(effectiveRaw);
      if (basisParsed.error) return summarize([], basisParsed.error);
      if (effectiveParsed.error) return summarize([], effectiveParsed.error);
      var indexed = indexComponents(netlist);
      var connector = options.connector || evidence.connector || null;
      var ground = options.ground || evidence.ground || 'GND';
      var checks = [];
      var usb = usbChecks(indexed, basisParsed.items, effectiveParsed.items, connector, ground);
      var power = powerChecks(indexed, effectiveParsed.items, ground);
      var bom = bomChecks(indexed, basisParsed.items, effectiveParsed.items);
      for (var i = 0; i < usb.length; i++) checks.push(usb[i]);
      for (var j = 0; j < power.length; j++) checks.push(power[j]);
      for (var k = 0; k < bom.length; k++) checks.push(bom[k]);
      return summarize(checks);
    } catch (error) {
      return summarize([], error && error.message ? error.message : String(error));
    }
  }

  function statusLabel(status) {
    if (status === 'pass') return '通过';
    if (status === 'fail') return '拦截';
    if (status === 'unknown') return '证据不足';
    return status;
  }

  function sourceNote(report) {
    if (report.kernelSource !== 'python-local-bridge') {
      return OFFLINE_WARNING + (report.bridgeError ? '\n' + report.bridgeError : '');
    }
    var note = '内核来源：本机 Python (pcb-doctor serve) · 已运行 9 类全规则';
    if (report.stages) {
      note += '\norderVerified: ' + report.orderVerified + (report.orderVerified ? '（整单已核验）' : '（整单未核验）');
      if (report.missingStages.length) note += '\n缺少阶段：' + report.missingStages.join('、');
      if (!report.orderVerified) note += '\n请用 CLI pre-order --require-full 复核整单。';
    }
    return note;
  }

  function formatReport(report) {
    var lines = [
      'PCB Doctor ' + (report.stages ? '发单核对' : '快速体检') + ' v' + VERSION,
      sourceNote(report),
      '结论：' + statusLabel(report.status),
      '健康度：' + report.healthScore,
      '阻断位号：' + (report.blockingDesignators.length ? report.blockingDesignators.join('、') : '无'),
      ''
    ];
    if (report.message) lines.push(report.message);
    var checks = (report.checks || []).filter(function (item) { return item.status !== 'pass'; });
    if (checks.length > 6) lines.push('以下列出前 6 项，共 ' + checks.length + ' 项需复核。');
    for (var i = 0; i < Math.min(6, checks.length); i++) {
      var item = checks[i];
      lines.push('[' + statusLabel(item.status) + '] ' + item.title + ' — ' + item.message);
    }
    lines.push('');
    lines.push(report.scopeNote || SCOPE_NOTE);
    if (!report.stages) lines.push('复验命令：python3 -m pcb_doctor audit <snapshot.json>');
    lines.push('开源：' + HOMEPAGE);
    lines.push(TOPIC);
    return lines.join('\n');
  }

  function showInformation(content, title) {
    var api = hostEda();
    if (api && api.sys_Dialog && typeof api.sys_Dialog.showInformationMessage === 'function') {
      api.sys_Dialog.showInformationMessage(content, title || 'PCB Doctor', '确定');
      return true;
    }
    return false;
  }

  async function readFileText(file, label) {
    if (!file || !file.size || typeof file.text !== 'function') {
      throw new Error('嘉立创 EDA 没有返回' + label);
    }
    return file.text();
  }

  async function resolveBridgeConfig(input) {
    input = input || {};
    if (input.bridgeEnabled === false) return null;
    var scope = typeof globalThis === 'undefined' ? {} : globalThis;
    var url = input.bridgeUrl || scope.__pcbDoctorBridgeUrl;
    var token = input.bridgeToken || ((!input.bridgeUrl || url === scope.__pcbDoctorBridgeUrl)
      && scope.__pcbDoctorBridgeToken);
    if (!url && !token && !input.bridgeEnabled && !scope.__pcbDoctorBridgeEnabled) {
      if (sessionBridge !== undefined) return sessionBridge;
      var api = hostEda();
      var storage = api && api.sys_Storage;
      if (!storage || typeof storage.getExtensionUserConfig !== 'function') return null;
      var stored = await storage.getExtensionUserConfig('pcbDoctorBridgeUrl');
      if (!stored) return null;
      url = stored;
      token = await storage.getExtensionUserConfig('pcbDoctorBridgeToken');
    }
    url = asText(url || DEFAULT_BRIDGE).replace(/\/$/, '');
    var urlMatch = /^http:\/\/(?:127\.0\.0\.1|localhost|\[::1\])(?::([0-9]{1,5}))?$/.exec(url);
    if (!urlMatch || (urlMatch[1] && (Number(urlMatch[1]) < 1 || Number(urlMatch[1]) > 65535))) {
      throw new Error('只允许本机回环地址。');
    }
    return { url: url, token: token || '' };
  }

  async function postToBridge(config, path, payload, timeoutMs) {
    var api = hostEda();
    var headers = { 'Content-Type': 'application/json' };
    if (config.token) headers.Authorization = 'Bearer ' + config.token;
    var controller = typeof AbortController === 'function' ? new AbortController() : null;
    var options = { headers: headers, redirect: 'error', credentials: 'omit' };
    var body = JSON.stringify(payload);
    var waitMs = Number.isFinite(timeoutMs) && timeoutMs > 0 ? timeoutMs : 5000;
    var timer;
    async function request() {
      var response;
      if (api && api.sys_ClientUrl && typeof api.sys_ClientUrl.request === 'function') {
        response = await api.sys_ClientUrl.request(config.url + path, 'POST', body, options);
      } else {
        if (controller) options.signal = controller.signal;
        options.method = 'POST';
        options.body = body;
        response = await fetch(config.url + path, options);
      }
      if (!response.ok) {
        throw new Error('HTTP ' + response.status);
      }
      var report = await response.json();
      if (!report || report.schema !== 'pcb-doctor/report/v2' ||
          ['pass', 'fail', 'unknown'].indexOf(report.status) < 0 ||
          typeof report.healthScore !== 'number' || !Number.isFinite(report.healthScore) ||
          !Array.isArray(report.checks) || !Array.isArray(report.blockingDesignators) ||
          !Array.isArray(report.missingStages) || typeof report.orderVerified !== 'boolean' ||
          (path === '/v1/pre-order' && !report.stages)) throw new Error('Invalid report');
      return report;
    }
    try {
      var timeout = new Promise(function (_, reject) {
        timer = setTimeout(function () {
          if (controller) controller.abort();
          reject(new Error('Timeout'));
        }, waitMs);
      });
      return await Promise.race([request(), timeout]);
    } finally {
      clearTimeout(timer);
    }
  }

  function upload(value) {
    var bytes = asBytes(value);
    if (!bytes) return value;
    if (typeof Buffer !== 'undefined') return { base64: Buffer.from(bytes).toString('base64') };
    var binary = '';
    for (var i = 0; i < bytes.length; i += 8192) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 8192));
    }
    return { base64: btoa(binary) };
  }

  async function tryPythonBridge(input, evidence, order) {
    try {
      var config = await resolveBridgeConfig(input);
      if (!config) return {};
      var payload = { evidence: evidence, connector: input.connector, ground: input.ground,
        includeHtml: input.includeHtml !== false };
      if (order) {
        payload.orderBom = upload(order.orderBom);
        payload.cplText = upload(order.cplText);
        payload.referenceCpl = upload(input.referenceCpl);
        payload.compareVariants = input.compareVariants;
        payload.intent = input.intent;
        payload.requireFull = input.requireFull;
        payload.projectPath = input.projectPath;
      }
      var report = await postToBridge(config, order ? '/v1/pre-order' : '/v1/audit', payload, input.bridgeTimeoutMs);
      report.kernelSource = 'python-local-bridge';
      report.partialRules = false;
      report.blockingPrimitiveIds = lookupPrimitiveIds(evidence.netlist, report.blockingDesignators);
      return { report: report };
    } catch (error) {
      return { error: /^HTTP [0-9]+$/.test(error.message)
        ? '本机服务拒绝请求（' + error.message + '），请检查令牌及输入。'
        : '无法连接本机服务，请检查地址、服务和扩展外部交互权限。' };
    }
  }

  function offlineReport(report, error) {
    report.kernelSource = 'extension-offline-subset';
    report.orderVerified = false;
    report.partialRules = true;
    report.warning = OFFLINE_WARNING;
    if (error) {
      report.bridgeFailed = true;
      report.bridgeError = error;
      if (report.status === 'pass') report.status = 'unknown';
    }
    return report;
  }

  async function openReport(api, html) {
    var bus = api && api.sys_MessageBus;
    if (!bus || typeof bus.subscribeOnce !== 'function' || typeof bus.publish !== 'function' ||
        !api.sys_IFrame || typeof api.sys_IFrame.openIFrame !== 'function') return false;
    var timer;
    try {
      var ready = new Promise(function (resolve) {
        bus.subscribeOnce('pcb-doctor:ready', resolve);
        timer = setTimeout(function () { resolve(false); }, 1500);
      });
      if (!await api.sys_IFrame.openIFrame('/report.html', 960, 700) || !await ready) return false;
      bus.publish('pcb-doctor:report', html);
      return true;
    } catch (error) {
      return false;
    } finally {
      clearTimeout(timer);
    }
  }

  async function present(report, title) {
    var selection = await selectBlocking(report);
    report.highlightTarget = selection.highlightTarget;
    var summary = report.classification ? formatMixup(report) : formatReport(report);
    if (!selection.selected && report.blockingDesignators.length) summary += '\n当前画布无法高亮，请按阻断位号定位。';
    var api = hostEda();
    if (report.htmlReport && await openReport(api, report.htmlReport)) {
      showInformation(summary, title);
    } else if (report.htmlReport && api && api.sys_FileSystem && typeof api.sys_FileSystem.saveFile === 'function' &&
        api.sys_Dialog && typeof api.sys_Dialog.showConfirmationMessage === 'function') {
      var name = 'pcb-doctor-report.html';
      if (await askConfirm(summary + '\n是否保存完整离线报告？', title, '保存 HTML', '关闭')) {
        try {
          await saveNamedFile(makeFile(name, report.htmlReport, 'text/html'), name);
        } catch (error) {
          showInformation('报告保存失败。\n' + summary, title);
        }
      }
    } else {
      showInformation(summary, title);
    }
    return report;
  }

  async function currentEvidence(input, includeVariants) {
    if (input.evidence) return input.evidence;
    if (input.netlist || input.basisBom || input.effectiveBom) {
      // Keep transport settings and order files out of the evidence snapshot.
      var snapshot = {};
      ['schema', 'project', 'schematic', 'edaVersion', 'variant', 'netlist', 'basisBom',
       'effectiveBom', 'omittedRefs', 'bomSource', 'schematicSha256'].forEach(function (field) {
        if (input[field] !== undefined) snapshot[field] = input[field];
      });
      return snapshot;
    }
    var api = hostEda();
    if (!api || !api.sch_ManufactureData) throw new Error('当前宿主无法读取原理图网表。');
    var manufacturing = api.sch_ManufactureData;
    var netlistFile = await manufacturing.getNetlistFile('schematic', 'JLCEDA');
    var bomFile = await manufacturing.getBomFile('assembly', 'csv');
    var meta = await readProjectMeta();
    meta.netlist = JSON.parse(await readFileText(netlistFile, '原理图网表'));
    meta.basisBom = await readFileText(bomFile, '默认装配 BOM');
    try {
      if (api.sys_Environment && typeof api.sys_Environment.getEditorCurrentVersion === 'function') {
        meta.edaVersion = await api.sys_Environment.getEditorCurrentVersion();
      }
    } catch (error) { /* 版本号缺失不影响网表检查。 */ }
    if (includeVariants && typeof manufacturing.getAssemblyVariantsConfigs === 'function') {
      meta.variants = await manufacturing.getAssemblyVariantsConfigs();
    }
    return buildSnapshot(meta);
  }

  async function quickAudit(input) {
    input = input || {};
    var report;
    try {
      var evidence = await currentEvidence(input);
      var result = await tryPythonBridge(input, evidence);
      report = result.report || offlineReport(quickCheck(evidence, input), result.error);
    } catch (error) {
      report = offlineReport(summarize([], asText(error.message || error)));
    }
    return present(report, 'PCB Doctor 一键首板快速体检');
  }

  async function selectBlocking(report) {
    var api = hostEda();
    var ids = report && report.blockingPrimitiveIds || [];
    var refs = report && report.blockingDesignators || [];
    var unavailable = { selected: false, highlightTarget: 'none-api-unavailable', reason: 'api-missing' };
    if (!api || (!ids.length && !refs.length)) return unavailable;
    var pcb = await pcbViewActive() || (!api.sch_SelectControl && !!api.pcb_SelectControl);
    var control = pcb ? api.pcb_SelectControl : api.sch_SelectControl;
    if (!control || typeof control.doSelectPrimitives !== 'function') return unavailable;
    try {
      // A PCB component and its schematic symbol may have different primitive IDs.
      var components = api.pcb_PrimitiveComponent;
      if (pcb && refs.length && components && typeof components.getAll === 'function') {
        ids = [];
        var all = await components.getAll();
        for (var i = 0; i < all.length; i++) {
          var part = all[i];
          var ref = part.getState_Designator ? part.getState_Designator() : part.designator;
          if (refs.indexOf(ref) < 0) continue;
          var id = part.getState_PrimitiveId ? part.getState_PrimitiveId() : part.primitiveId;
          if (id) ids.push(id);
        }
      }
      if (!ids.length || await control.doSelectPrimitives(ids) === false) return unavailable;
      return { selected: true, highlightTarget: pcb ? 'pcb' : 'sch', reason: 'called' };
    } catch (error) {
      unavailable.reason = asText(error.message || error);
      return unavailable;
    }
  }

  function pickVariant(variants) {
    if (!Array.isArray(variants) || !variants.length) {
      return { value: 'current-export', text: '当前导出' };
    }
    for (var i = 0; i < variants.length; i++) {
      var item = variants[i] || {};
      var text = asText(item.text);
      var value = asText(item.value);
      if (value === 'basis' || text === 'Basis' || text === 'basis' || text === '基础') {
        return { value: value, text: text || value };
      }
    }
    var first = variants[0] || {};
    return { value: asText(first.value), text: asText(first.text) || asText(first.value) || '当前导出' };
  }

  function buildSnapshot(parts) {
    parts = parts || {};
    var basisBom = asText(parts.basisBom);
    var effectiveBom = parts.effectiveBom == null ? basisBom : asText(parts.effectiveBom);
    return {
      schema: SCHEMA,
      edaVersion: asText(parts.edaVersion),
      project: asText(parts.project),
      schematic: asText(parts.schematic),
      variant: parts.variant && typeof parts.variant === 'object'
        ? { value: asText(parts.variant.value), text: asText(parts.variant.text) }
        : pickVariant(parts.variants),
      netlist: parts.netlist || {},
      basisBom: basisBom,
      effectiveBom: effectiveBom,
      omittedRefs: Array.isArray(parts.omittedRefs) ? parts.omittedRefs.slice() : [],
      bomSource: asText(parts.bomSource) || 'easyeda-extension-current-export',
      variants: Array.isArray(parts.variants) ? parts.variants : [],
      note: parts.note || SCOPE_NOTE
    };
  }

  async function readProjectMeta() {
    var api = hostEda();
    var meta = { project: '', schematic: '' };
    if (!api) return meta;
    try {
      if (api.dmt_Project && typeof api.dmt_Project.getCurrentProjectInfo === 'function') {
        var project = await api.dmt_Project.getCurrentProjectInfo();
        meta.project = asText(project && (project.name || project.projectName || project.path));
      }
    } catch (error) { /* 工程名缺失时仍保存网表与 BOM。 */ }
    if (!meta.project) {
      try {
        if (api.dmt_Project && typeof api.dmt_Project.getCurrentProjectPath === 'function') {
          meta.project = asText(await api.dmt_Project.getCurrentProjectPath());
        }
      } catch (error) { /* 同上。 */ }
    }
    if (meta.project) {
      var pieces = meta.project.split(/[\\/]/);
      meta.project = pieces[pieces.length - 1] || meta.project;
    }
    try {
      if (api.dmt_Schematic && typeof api.dmt_Schematic.getCurrentSchematicInfo === 'function') {
        var schematic = await api.dmt_Schematic.getCurrentSchematicInfo();
        meta.schematic = asText(schematic && schematic.name);
      }
    } catch (error) { /* 原理图名缺失时写入空字符串，CLI 会返回 unknown。 */ }
    return meta;
  }

  function makeFile(name, text, mime) {
    var payload = typeof text === 'string' ? text : '';
    if (typeof Blob !== 'function') return payload;
    var blob = new Blob([payload], { type: mime });
    if (typeof File === 'function') {
      try {
        return new File([blob], name, { type: mime });
      } catch (error) {
        return blob;
      }
    }
    return blob;
  }

  async function saveNamedFile(fileData, fileName) {
    var api = hostEda();
    if (!api || !api.sys_FileSystem || typeof api.sys_FileSystem.saveFile !== 'function') {
      throw new Error('当前宿主没有 eda.sys_FileSystem.saveFile，无法保存文件。');
    }
    await api.sys_FileSystem.saveFile(fileData, fileName);
  }

  function askConfirm(content, title, okLabel, cancelLabel) {
    return new Promise(function (resolve) {
      var api = hostEda();
      var dialog = api && api.sys_Dialog;
      if (!dialog || typeof dialog.showConfirmationMessage !== 'function') {
        resolve(false);
        return;
      }
      var settled = false;
      function finish(value) {
        if (settled) return;
        settled = true;
        resolve(!!value);
      }
      try {
        var result = dialog.showConfirmationMessage(content, title, okLabel, cancelLabel, finish);
        if (typeof result === 'boolean') finish(result);
        else if (result && typeof result.then === 'function') result.then(finish, function () { finish(false); });
      } catch (error) {
        finish(false);
      }
    });
  }

  async function pcbViewActive() {
    var api = hostEda();
    if (!api) return false;
    try {
      if (api.dmt_Pcb && typeof api.dmt_Pcb.getCurrentPcbInfo === 'function') {
        var info = await api.dmt_Pcb.getCurrentPcbInfo();
        if (info && (info.uuid || info.name)) return true;
      }
    } catch (error) { /* 原理图视图没有当前 PCB。 */ }
    try {
      var editor = api.dmt_EditorControl;
      if (editor && typeof editor.getCurrentTabInfo === 'function') {
        var tab = await editor.getCurrentTabInfo();
        var kind = asText(tab && (tab.docType || tab.type || tab.editorType)).toLowerCase();
        if (kind.indexOf('pcb') >= 0) return true;
      }
    } catch (error) { /* 无法判断视图时不提示导出 CPL。 */ }
    return false;
  }

  async function exportSnapshot() {
    var api = hostEda();
    if (!api || !api.sch_ManufactureData) {
      var offline = '当前不在嘉立创 EDA 扩展宿主内，无法导出取证快照。';
      showInformation(offline, 'PCB Doctor 导出快照');
      return { status: 'unknown', message: offline };
    }
    try {
      var snapshot = await currentEvidence({}, true);
      var jsonName = 'pcb-doctor-snapshot.json';
      await saveNamedFile(makeFile(jsonName, JSON.stringify(snapshot, null, 2) + '\n', 'application/json'), jsonName);
      var saved = [jsonName];
      if (await pcbViewActive()) {
        var accepted = await askConfirm(
          '当前位于 PCB 视图。是否同时保存贴片坐标 CPL（csv），供 pcb-doctor pack-check 复验？',
          '导出贴片坐标',
          '保存 CPL',
          '跳过'
        );
        if (accepted && api.pcb_ManufactureData && typeof api.pcb_ManufactureData.getPickAndPlaceFile === 'function') {
          var cplFile = await api.pcb_ManufactureData.getPickAndPlaceFile('cpl', 'csv');
          if (!cplFile || !cplFile.size) throw new Error('嘉立创 EDA 没有返回贴片坐标');
          var cplName = 'pcb-doctor-cpl.csv';
          await saveNamedFile(cplFile, cplName);
          saved.push(cplName);
        }
      }
      showInformation(
        '已请求保存：' + saved.join('、') + '\n' +
        '该快照是当前有效导出，omittedRefs 为空，不能代替变体 .evar 差集。\n' +
        '深度交叉与隔离修复请运行：\npython3 -m pcb_doctor audit pcb-doctor-snapshot.json\n' + TOPIC,
        'PCB Doctor 导出快照'
      );
      return { status: 'pass', saved: saved, snapshot: snapshot };
    } catch (error) {
      var message = error && error.message ? error.message : String(error);
      showInformation(message, 'PCB Doctor 导出快照');
      return { status: 'unknown', message: message };
    }
  }

  function about() {
    var content = [
      'PCB Doctor 投板体检门禁 v' + VERSION,
      '开源协议：MIT',
      '开源地址：' + HOMEPAGE,
      '话题：' + TOPIC,
      '',
      SCOPE_NOTE,
      'CLI：python3 -m pcb_doctor',
      'MCP：python3 -m pcb_doctor.mcp_server'
    ].join('\n');
    var api = hostEda();
    var dialog = api && api.sys_Dialog;
    if (dialog && typeof dialog.showInputDialog === 'function') {
      dialog.showInputDialog(content + '\n\n连接 ' + DEFAULT_BRIDGE + '，仅本次会话有效。\n粘贴 pcb-doctor serve 令牌，免令牌模式填 -，填 off 断开。',
        '', '关于 PCB Doctor', 'password', '', {}, function (value) {
          if (!value) return;
          sessionBridge = value === 'off' ? null : { url: DEFAULT_BRIDGE, token: value === '-' ? '' : value };
        });
    } else {
      showInformation(content, '关于 PCB Doctor');
    }
    return content;
  }

  function activate() {
    return undefined;
  }

  function asBytes(value) {
    if (!value || typeof value === 'string') return null;
    if (typeof Uint8Array !== 'undefined' && value instanceof Uint8Array) return value;
    return null;
  }

  function decodeUtf16(bytes, little) {
    var text = '';
    for (var i = 2; i + 1 < bytes.length; i += 2) {
      var lo = little ? bytes[i] : bytes[i + 1];
      var hi = little ? bytes[i + 1] : bytes[i];
      text += String.fromCharCode(lo | (hi << 8));
    }
    return text;
  }

  function decodeOrderText(value, label) {
    if (value == null || value === '') return { error: '缺少' + label };
    if (typeof value === 'string') {
      if (value.charCodeAt(0) === 0xfeff) value = value.slice(1);
      if (!value.replace(/\s/g, '')) return { error: label + '是空的' };
      return { text: value };
    }
    var bytes = asBytes(value);
    if (!bytes) return { error: label + '不是文本或字节' };
    if (!bytes.length) return { error: label + '是空的' };
    var text = '';
    if (bytes.length >= 2 && bytes[0] === 0xff && bytes[1] === 0xfe) {
      text = decodeUtf16(bytes, true);
    } else if (bytes.length >= 2 && bytes[0] === 0xfe && bytes[1] === 0xff) {
      text = decodeUtf16(bytes, false);
    } else if (typeof TextDecoder === 'function') {
      try {
        text = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
      } catch (error) {
        return { error: label + '不是有效的 UTF-8 或 UTF-16 文本' };
      }
    } else {
      return { error: '当前环境无法解码' + label };
    }
    if (text.charCodeAt(0) === 0xfeff) text = text.slice(1);
    if (text.indexOf('\u0000') >= 0) return { error: label + '包含无效的空字符' };
    if (!text.replace(/\s/g, '')) return { error: label + '是空的' };
    return { text: text };
  }

  function normalizeOmitted(raw) {
    if (!Array.isArray(raw)) return { error: 'omittedRefs 必须是位号列表' };
    var list = [];
    var seen = {};
    for (var i = 0; i < raw.length; i++) {
      if (typeof raw[i] !== 'string' || !raw[i].replace(/^\s+|\s+$/g, '')) {
        return { error: 'omittedRefs 含无效位号' };
      }
      var ref = raw[i].replace(/^\s+|\s+$/g, '');
      if (seen[ref]) return { error: 'omittedRefs 包含重复位号：' + ref };
      seen[ref] = true;
      list.push(ref);
    }
    return { list: list };
  }

  function samePart(left, right) {
    for (var i = 0; i < BOM_FIELDS.length; i++) {
      var name = BOM_FIELDS[i];
      if ((left && left[name]) !== (right && right[name])) return false;
    }
    return true;
  }

  function assemblyAgrees(basis, effective, omitted) {
    var basisRefs = Object.keys(basis);
    var removed = {};
    for (var i = 0; i < basisRefs.length; i++) {
      if (!Object.prototype.hasOwnProperty.call(effective, basisRefs[i])) removed[basisRefs[i]] = true;
      else if (!samePart(basis[basisRefs[i]], effective[basisRefs[i]])) {
        return '位号 ' + basisRefs[i] + ' 的物料属性在基础 BOM 与当前变体 BOM 之间不一致';
      }
    }
    var effectiveRefs = Object.keys(effective);
    for (var j = 0; j < effectiveRefs.length; j++) {
      if (!Object.prototype.hasOwnProperty.call(basis, effectiveRefs[j])) {
        return '当前变体 BOM 新增了基础 BOM 没有的位号 ' + effectiveRefs[j];
      }
    }
    if (Object.keys(removed).length !== omitted.length) {
      return '当前变体 BOM 的位号差集与 omittedRefs 不一致';
    }
    for (var k = 0; k < omitted.length; k++) {
      if (!removed[omitted[k]]) return 'omittedRefs 与当前变体实际漏装位号不一致';
    }
    return '';
  }

  var CPL_ROLES = {
    ref: /^(designator|refdes|reference|位号|元件位号|器件位号|参考位号)$/,
    x: /^(midx|centerx|centrex|posx|positionx|中心x|中间x|x坐标|坐标x|x)$/,
    y: /^(midy|centery|centrey|posy|positiony|中心y|中间y|y坐标|坐标y|y)$/,
    layer: /^(layer|side|tb|图层|层|板层|面)$/,
    rotation: /^(rotation|rot|orientation|angle|旋转角度|旋转|角度|方向)$/,
    footprint: /^(footprint|package|pattern|封装)$/
  };

  function compact(text) {
    return text.toLowerCase().replace(/[\s_\-./\\]+/g, '');
  }

  function cplMeasure(value, headerUnit) {
    var m = value.match(/^([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(mm|mil|inch|in)?$/i);
    if (!m || !isFinite(Number(m[1]))) return null;
    var unit = (m[2] || '').toLowerCase().replace(/^in$/, 'inch');
    if (unit && headerUnit && headerUnit !== unit) return null;
    return unit || headerUnit || '';
  }

  function parseCpl(rawText) {
    if (typeof rawText !== 'string') return { error: '贴片坐标格式损坏' };
    var body = rawText.replace(/^\uFEFF/, '').split(/\r\n|\r|\n/).filter(function (line) { return line.trim(); });
    if (!body.length) return { error: '缺少贴片坐标' };
    var delimiter = body[0].indexOf('\t') >= 0 ? '\t' : ',';
    var header = splitCsvLine(body[0], delimiter);
    var cols = Object.create(null);
    var units = {};
    var roles = Object.keys(CPL_ROLES);
    for (var c = 0; c < header.length; c++) {
      var name = compact(header[c].replace(/[(（][^)）]*[)）]/g, ''));
      for (var k = 0; k < roles.length; k++) {
        var role = roles[k];
        if (!CPL_ROLES[role].test(name)) continue;
        if (cols[role] !== undefined) return { error: '贴片坐标存在重复列 ' + header[c] };
        cols[role] = c;
        if (role === 'x' || role === 'y') {
          var match = header[c].match(/[(（]\s*(mm|mil|inch|in)\s*[)）]/i);
          if (/[(（]/.test(header[c]) && !match) return { error: '贴片中心单位不明确' };
          if (match) units[role] = match[1].toLowerCase().replace(/^in$/, 'inch');
        }
      }
    }
    if (['ref', 'x', 'y', 'layer', 'rotation'].some(function (key) { return cols[key] === undefined; })) {
      return { error: '贴片坐标需要位号、中心 X/Y、面别和旋转角' };
    }
    var refs = [];
    var seen = Object.create(null);
    var footprints = Object.create(null);
    for (var row = 1; row < body.length; row++) {
      var cells = splitCsvLine(body[row], delimiter).map(function (text) { return text.trim(); });
      if (cells.length !== header.length) return { error: '贴片坐标第 ' + (row + 1) + ' 行列数与表头不匹配' };
      var ref = cells[cols.ref];
      if (!/^[A-Za-z][A-Za-z0-9_-]*$/.test(ref) || seen[ref]) {
        return { invalid: ref || '?', error: '贴片坐标位号无效或重复 ' + ref };
      }
      seen[ref] = true;
      var x = cplMeasure(cells[cols.x], units.x);
      var y = cplMeasure(cells[cols.y], units.y);
      var rotation = cells[cols.rotation].match(/^([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(?:°|deg(?:rees)?)?$/i);
      var side = compact(cells[cols.layer]);
      if (x === null || y === null || (x && y && x !== y) || !rotation || !isFinite(Number(rotation[1])) ||
          !/^(t|top|toplayer|front|fcu|顶|顶层|正面|b|bot|bottom|bottomlayer|back|bcu|底|底层|背面)$/.test(side)) {
        return { invalid: ref, error: ref + ' 的中心坐标、单位、面别或旋转角无效' };
      }
      if (cols.footprint !== undefined) footprints[ref] = cells[cols.footprint];
      refs.push(ref);
    }
    if (!refs.length) return { error: '贴片坐标没有任何器件' };
    return { refs: refs, footprints: footprints };
  }

  function lookupPrimitiveIds(netlist, designators) {
    var ids = [];
    if (!netlist || !designators.length) return ids;
    try {
      var indexed = indexComponents(netlist.components ? netlist : { components: {} });
      if (netlist.version && netlist.version !== '2.0.0') return ids;
      for (var i = 0; i < designators.length; i++) {
        var record = indexed.byRef[designators[i]];
        if (record && record.id && ids.indexOf(record.id) < 0) ids.push(record.id);
      }
    } catch (error) {
      return [];
    }
    return ids;
  }

  function mixupResult(classification, status, message, blocking, primitiveIds) {
    var refs = (blocking || []).slice();
    refs.sort();
    return {
      schema: 'pcb-doctor/order-mixup/v1',
      scope: 'assembly-and-cpl-format',
      orderVerified: false,
      version: VERSION,
      classification: classification,
      status: status,
      message: message,
      blockingDesignators: refs,
      blockingPrimitiveIds: primitiveIds || []
    };
  }

  function checkOrderMixup(input) {
    input = input || {};
    if (!input || typeof input !== 'object') {
      return mixupResult('unknown', 'unknown', '发单核对输入不是对象。', []);
    }
    var omitted = normalizeOmitted(input.omittedRefs);
    if (omitted.error) return mixupResult('unknown', 'unknown', omitted.error + '。', []);
    var basisText = decodeOrderText(input.basisBom, '基础 BOM');
    var effectiveText = decodeOrderText(input.effectiveBom, '当前有效 BOM');
    var orderText = decodeOrderText(input.orderBom, '发单 BOM');
    var cplText = decodeOrderText(input.cplText, '贴片坐标');
    if (basisText.error || effectiveText.error || orderText.error || cplText.error) {
      var reason = basisText.error || effectiveText.error || orderText.error || cplText.error;
      return mixupResult('unknown', 'unknown', reason + '。输入不完整或格式损坏，不能判断发单文件是否属于当前变体。', []);
    }
    var basis = parseBom(basisText.text);
    var effective = parseBom(effectiveText.text);
    var order = parseBom(orderText.text);
    var cpl = parseCpl(cplText.text);
    if (cpl.invalid && !basis.error && !effective.error && !order.error) {
      return mixupResult('invalid', 'fail', cpl.error + '。', [cpl.invalid],
                         lookupPrimitiveIds(input.netlist, [cpl.invalid]));
    }
    if (basis.error || effective.error || order.error || cpl.error) {
      var broken = basis.error || effective.error || order.error || cpl.error;
      return mixupResult('unknown', 'unknown', broken + '。发单文件或当前变体 BOM 格式损坏。', []);
    }
    var disagree = assemblyAgrees(basis.items, effective.items, omitted.list);
    if (disagree) return mixupResult('unknown', 'unknown', disagree + '。', []);
    if (input.netlist) {
      try {
        var indexed = indexComponents(input.netlist);
        var mismatch = Object.keys(basis.items).some(function (ref) {
          var record = indexed.byRef[ref];
          return !record || record.props['Add into BOM'] !== 'yes' || record.props['Convert to PCB'] !== 'yes' ||
            !samePart(basis.items[ref], bomFields(record.props));
        }) || indexed.order.some(function (ref) {
          var props = indexed.byRef[ref].props;
          return props['Add into BOM'] === 'yes' && props['Convert to PCB'] === 'yes' && !basis.items[ref];
        });
        if (mismatch) return mixupResult('unknown', 'unknown', '基础 BOM 与所给网表不一致，请重新取证。', []);
      } catch (error) {
        return mixupResult('unknown', 'unknown', '无法核验所给网表，' + error.message, []);
      }
    }

    var blocking = [];
    var seen = {};
    function block(ref) {
      if (!ref || seen[ref]) return;
      seen[ref] = true;
      blocking.push(ref);
    }
    var omittedMap = {};
    for (var i = 0; i < omitted.list.length; i++) omittedMap[omitted.list[i]] = true;
    var orderRefs = Object.keys(order.items);
    var orderMap = {};
    for (var o = 0; o < orderRefs.length; o++) orderMap[orderRefs[o]] = true;
    var cplMap = {};
    for (var c = 0; c < cpl.refs.length; c++) cplMap[cpl.refs[c]] = true;
    for (var n = 0; n < omitted.list.length; n++) {
      var leaked = omitted.list[n];
      if (orderMap[leaked] || cplMap[leaked]) block(leaked);
    }
    for (var a = 0; a < orderRefs.length; a++) {
      var orderRef = orderRefs[a];
      if (!Object.prototype.hasOwnProperty.call(effective.items, orderRef) ||
          !samePart(order.items[orderRef], effective.items[orderRef])) {
        block(orderRef);
      }
    }
    for (var p = 0; p < cpl.refs.length; p++) {
      var cplRef = cpl.refs[p];
      if (!effective.items[cplRef] ||
          (cpl.footprints[cplRef] !== undefined && cpl.footprints[cplRef] !== effective.items[cplRef].Footprint)) {
        block(cplRef);
      }
    }
    var fitted = Object.keys(effective.items);
    for (var f = 0; f < fitted.length; f++) {
      if (!orderMap[fitted[f]] || !cplMap[fitted[f]]) block(fitted[f]);
    }
    var primitiveIds = lookupPrimitiveIds(input.netlist, blocking);
    if (!blocking.length) {
      return mixupResult(
        'target',
        'pass',
        '发单 BOM 与所给装配基准一致，贴片表位号和字段格式通过。未与 PCB 对照中心、面别和旋转，未核验 Gerber。',
        [],
        []
      );
    }
    var leakedNames = [];
    var foreignNames = [];
    for (var b = 0; b < blocking.length; b++) {
      if (omittedMap[blocking[b]]) leakedNames.push(blocking[b]);
      else foreignNames.push(blocking[b]);
    }
    var parts = [];
    if (leakedNames.length) {
      parts.push(leakedNames.join('、') + ' 已声明不装配，但仍残留在发单 BOM 或贴片坐标中');
    }
    if (foreignNames.length) {
      parts.push(foreignNames.join('、') + ' 与当前变体装配不一致，疑似混入另一版本器件或发单文件互相错配');
    }
    return mixupResult(
      'mixed',
      'fail',
      '发单文件与当前变体混包：' + parts.join('；') + '。',
      blocking,
      primitiveIds
    );
  }

  function classificationLabel(classification) {
    if (classification === 'target') return '与所给装配基准一致';
    if (classification === 'invalid') return '贴片表数据异常';
    if (classification === 'mixed') return '混包';
    return '无法判断';
  }

  function formatMixup(report) {
    var lines = [
      'PCB Doctor 核对发单混包 v' + VERSION,
      sourceNote(report),
      '归属：' + classificationLabel(report.classification),
      '结论：' + statusLabel(report.status),
      '阻断位号：' + (report.blockingDesignators && report.blockingDesignators.length
        ? report.blockingDesignators.join('、') : '无'),
      '',
      report.message || '',
      '',
      '若宿主不能选择文件，请先导出取证快照，再运行：',
      'python3 -m pcb_doctor pre-order pcb-doctor-snapshot.json --bom 发单.csv --cpl 贴片.csv',
      '或启动 MCP：python3 -m pcb_doctor.mcp_server',
      HOMEPAGE
    ];
    return lines.join('\n');
  }

  function orderGuide() {
    return [
      '没有读到完整的发单 BOM 和贴片坐标，不能判断是否混包。',
      '请重新打开「核对发单混包」，先选择待下单 BOM（csv），再选择贴片坐标 CPL（csv，可为逗号或 TAB，UTF-8 或 UTF-16）。',
      '如果扩展宿主没有文件选择框，或你取消了选择，请改用「导出取证快照 JSON」，然后在仓库运行：',
      'python3 -m pcb_doctor pre-order pcb-doctor-snapshot.json --bom 发单.csv --cpl 贴片.csv',
      '或启动 MCP：python3 -m pcb_doctor.mcp_server'
    ].join('\n');
  }

  async function readPickedFile(file) {
    if (file == null || file === '') return null;
    if (typeof file === 'string') return file;
    if (asBytes(file)) return file;
    try {
      if (typeof file.arrayBuffer === 'function') return new Uint8Array(await file.arrayBuffer());
    } catch (error) { /* 退回文本读取。 */ }
    if (typeof file.text === 'function') return file.text();
    return null;
  }

  async function pickOrderFile(extensions) {
    var api = hostEda();
    var fs = api && api.sys_FileSystem;
    if (!fs || typeof fs.openReadFileDialog !== 'function') return null;
    try {
      return await fs.openReadFileDialog(extensions, false);
    } catch (error) {
      return null;
    }
  }

  async function orderCheck(input) {
    input = input || {};
    var title = 'PCB Doctor 核对发单混包';
    var order = { orderBom: input.orderBom, cplText: input.cplText != null ? input.cplText : input.cpl };
    var report;
    try {
      var interactive = !input.evidence && !input.netlist;
      var api = hostEda();
      if (interactive && (!order.orderBom || !order.cplText) &&
          api && api.sys_FileSystem && typeof api.sys_FileSystem.openReadFileDialog === 'function') {
        showInformation('请选择待下单的发单 BOM 和贴片坐标 CPL。', title);
        if (!order.orderBom) order.orderBom = await readPickedFile(await pickOrderFile(['csv', 'txt']));
        if (!order.cplText) order.cplText = await readPickedFile(await pickOrderFile(['csv', 'txt']));
      }
      if (interactive && (!order.orderBom || !order.cplText)) {
        report = offlineReport(mixupResult('unknown', 'unknown', orderGuide(), []));
      } else {
        var evidence = await currentEvidence(input);
        var result = await tryPythonBridge(input, evidence, order);
        report = result.report || offlineReport(checkOrderMixup(Object.assign({}, evidence, order)), result.error);
        if (interactive) {
          report.message = '本次以编辑器默认导出的 BOM 为基准，未确认所选变体。' + (report.message || '');
        }
      }
    } catch (error) {
      report = offlineReport(mixupResult('unknown', 'unknown', asText(error.message || error), []));
    }
    return present(report, title);
  }

  return {
    activate: activate,
    quickAudit: quickAudit,
    orderCheck: orderCheck,
    exportSnapshot: exportSnapshot,
    about: about,
    quickCheck: quickCheck,
    checkOrderMixup: checkOrderMixup,
    buildSnapshot: buildSnapshot,
    formatReport: formatReport,
    selectBlocking: selectBlocking,
    SCHEMA: SCHEMA,
    VERSION: VERSION,
    SCOPE_NOTE: SCOPE_NOTE
  };
}));
