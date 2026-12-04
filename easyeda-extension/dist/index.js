/**
 * PCB Doctor EasyEDA Pro extension entry.
 *
 * UMD/CommonJS, no bundler. EasyEDA Pro reads `edaEsbuildExportName`.
 * Node can `require()` this file and call `quickCheck(evidence)`.
 *
 * The in-editor quick audit inspects the current schematic netlist and the
 * default assembly BOM only. Variant `.evar` diffs and isolated repair stay
 * on the exported snapshot plus the CLI / MCP.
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

  var VERSION = '0.5.0';
  var SCHEMA = 'pcb-doctor/easyeda-assembly/v1';
  var HOMEPAGE = 'https://github.com/lsaac1208/pcb-doctor';
  var TOPIC = '#嘉立创EDA AI生态热身赛';
  var RD_OHMS = 5100;
  var SCOPE_NOTE = '界面内快速体检检查当前有效导出状态（原理图 .enet 与默认装配 BOM）。变体 .evar 深度交叉与隔离修复请使用导出快照 + CLI/MCP。';
  var POWER_PIN = /^V_?(?:DD[A-Z0-9_]*|CC[A-Z0-9_]*|IN[0-9]*|BUS|BAT)|\+?\d+(?:V\d+|(?:\.\d+)?V)$/;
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
    var components = {};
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
          }
        } else {
          current += ch;
        }
      } else if (ch === '"') {
        quoted = true;
      } else if (ch === delimiter) {
        cells.push(current);
        current = '';
      } else {
        current += ch;
      }
    }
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
    var columns = {};
    for (var c = 0; c < header.length; c++) columns[header[c]] = c;
    var required = ['Designator', 'Quantity'].concat(BOM_FIELDS);
    for (var r = 0; r < required.length; r++) {
      if (!Object.prototype.hasOwnProperty.call(columns, required[r])) {
        return { error: 'BOM 缺少位号、数量或器件标识列' };
      }
    }
    var items = {};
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
        if (Object.prototype.hasOwnProperty.call(items, ref)) return { error: 'BOM 位号重复：' + ref };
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

  function usbChecks(indexed, basis, effective, connector, ground) {
    var checks = [];
    var resistors = between(indexed, 'R');
    var connectors = connectorRefs(indexed, connector);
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
      var ccNets = {};
      ccNets[cc[0][0].net] = true;
      ccNets[cc[1][0].net] = true;
      var tied = Object.keys(ccNets).length === 1;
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
        if (!grounded) {
          status = 'unknown';
          message = '接口的 GND 引脚无法与 ' + ground + ' 对应。';
        } else if (tied || !pin.net || pin.net === ground) {
          status = 'fail';
          message = 'CC 引脚未连接独立受电网络，可能悬空、对地短接或与另一 CC 相连。';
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
          } else if (partValue !== netValue || supplier !== netFields['Supplier Part']) {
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
      if (props['Convert to PCB'] !== 'yes' || props['Add into BOM'] !== 'yes') continue;
      var fields = bomFields(props);
      var messages = [];
      if (!Object.prototype.hasOwnProperty.call(basis, ref)) messages.push('基础 BOM 缺少该位号');
      if (!Object.prototype.hasOwnProperty.call(effective, ref)) messages.push('当前导出 BOM 缺少该位号');
      var sources = [['basisBom', basis], ['effectiveBom', effective]];
      for (var s = 0; s < sources.length; s++) {
        var bom = sources[s][1];
        if (!Object.prototype.hasOwnProperty.call(bom, ref)) continue;
        var drifted = [];
        var names = ['Footprint', 'Value', 'Supplier Part'];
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

  function formatReport(report) {
    var lines = [
      'PCB Doctor 快速体检 v' + VERSION,
      '结论：' + statusLabel(report.status),
      '健康度：' + report.healthScore,
      '阻断位号：' + (report.blockingDesignators.length ? report.blockingDesignators.join('、') : '无'),
      ''
    ];
    var checks = report.checks || [];
    for (var i = 0; i < checks.length; i++) {
      var item = checks[i];
      lines.push('[' + statusLabel(item.status) + '] ' + item.title + ' — ' + item.message);
    }
    lines.push('');
    lines.push(report.scopeNote || SCOPE_NOTE);
    lines.push('复验命令：python3 -m pcb_doctor audit <snapshot.json>');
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

  async function quickAudit() {
    var api = hostEda();
    if (!api || !api.sch_ManufactureData) {
      var offline = '当前不在嘉立创 EDA 扩展宿主内，无法读取原理图网表。';
      showInformation(offline + '\n' + SCOPE_NOTE, 'PCB Doctor 快速体检');
      return { status: 'unknown', message: offline, scopeNote: SCOPE_NOTE };
    }
    try {
      var manufacturing = api.sch_ManufactureData;
      var netlistFile = await manufacturing.getNetlistFile('schematic', 'JLCEDA');
      var bomFile = await manufacturing.getBomFile('assembly', 'csv');
      var netlist = JSON.parse(await readFileText(netlistFile, '原理图网表'));
      var bom = await readFileText(bomFile, '默认装配 BOM');
      var report = quickCheck({
        schema: SCHEMA,
        netlist: netlist,
        basisBom: bom,
        effectiveBom: bom,
        bomSource: 'easyeda-extension-current-export'
      });
      showInformation(formatReport(report), 'PCB Doctor 一键首板快速体检');
      await selectBlocking(report);
      return report;
    } catch (error) {
      var message = error && error.message ? error.message : String(error);
      showInformation(message + '\n' + SCOPE_NOTE, 'PCB Doctor 快速体检');
      return { status: 'unknown', message: message, scopeNote: SCOPE_NOTE };
    }
  }

  async function selectBlocking(report) {
    var ids = report && report.blockingPrimitiveIds || [];
    if (!ids.length) return { selected: false, reason: 'none' };
    var api = hostEda();
    var select = api && api.sch_SelectControl && api.sch_SelectControl.doSelectPrimitives;
    if (typeof select !== 'function') return { selected: false, reason: 'api-missing' };
    try {
      var ok = await select.call(api.sch_SelectControl, ids);
      return { selected: ok !== false, reason: 'called' };
    } catch (error) {
      return { selected: false, reason: error && error.message ? error.message : String(error) };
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
        if (result && typeof result.then === 'function') result.then(finish, function () { finish(false); });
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
      var manufacturing = api.sch_ManufactureData;
      var netlistFile = await manufacturing.getNetlistFile('schematic', 'JLCEDA');
      var bomFile = await manufacturing.getBomFile('assembly', 'csv');
      var variants = typeof manufacturing.getAssemblyVariantsConfigs === 'function'
        ? await manufacturing.getAssemblyVariantsConfigs()
        : [];
      var edaVersion = '';
      if (api.sys_Environment && typeof api.sys_Environment.getEditorCurrentVersion === 'function') {
        edaVersion = asText(await api.sys_Environment.getEditorCurrentVersion());
      }
      var meta = await readProjectMeta();
      var bom = await readFileText(bomFile, '默认装配 BOM');
      var snapshot = buildSnapshot({
        edaVersion: edaVersion,
        project: meta.project,
        schematic: meta.schematic,
        variants: variants,
        netlist: JSON.parse(await readFileText(netlistFile, '原理图网表')),
        basisBom: bom,
        effectiveBom: bom,
        omittedRefs: [],
        bomSource: 'easyeda-extension-current-export'
      });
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
    showInformation(content, '关于 PCB Doctor');
    return content;
  }

  function activate() {
    return undefined;
  }

  return {
    activate: activate,
    quickAudit: quickAudit,
    exportSnapshot: exportSnapshot,
    about: about,
    quickCheck: quickCheck,
    buildSnapshot: buildSnapshot,
    formatReport: formatReport,
    selectBlocking: selectBlocking,
    SCHEMA: SCHEMA,
    VERSION: VERSION,
    SCOPE_NOTE: SCOPE_NOTE
  };
}));
