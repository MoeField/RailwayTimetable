/* Browser-side railway planner.
 *
 * This is a JavaScript port of src/railwaytimetable/router.py.  It keeps the
 * same line-aware R/S graph, timetable lookup, transfer-time file matching,
 * Dijkstra search and result shape.  The Python implementation remains the
 * reference implementation for parity tests and optional server-side use.
 *
 * Exposes window.RailwayPlanner (or module.exports under Node).
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.RailwayPlanner = factory();
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const DWELL_MIN = 0.4;
  const NIGHT = 1440;
  const SEP = '\u0001';

  const SYNTHETIC_LINES = {
    'ic:connector_bus': {
      name: '广州城际（连接段）',
      service_class: 'bus_intercity',
      color: '#6a994e',
      is_metro: false,
    },
    'ic:connector_ticket': {
      name: '国铁城际（连接段）',
      service_class: 'ticket_12306',
      color: '#b91c1c',
      is_metro: false,
    },
  };

  const TYPE_ALIASES = {
    in_station: 'in_station',
    inside: 'in_station',
    same_station: 'in_station',
    '站内': 'in_station',
    '同站': 'in_station',
    out_of_station: 'out_of_station',
    out: 'out_of_station',
    '站外': 'out_of_station',
    '出站': 'out_of_station',
    same_platform: 'same_platform',
    '同台': 'same_platform',
    hk_transfer: 'hk_transfer',
    '香港换乘': 'hk_transfer',
    hk_boarding: 'hk_boarding',
    '香港上车': 'hk_boarding',
    border: 'border',
    border_crossing: 'border',
    '口岸': 'border',
    '跨境': 'border',
    shuttle: 'shuttle',
    shuttle_bus: 'shuttle',
    '接驳': 'shuttle',
    '接驳车': 'shuttle',
  };

  const DEFAULTS = {
    in_station_metro: { walk: 3.0, run: 2.0 },
    in_station_rail: { walk: 5.0, run: 3.0 },
    in_station_mixed: { walk: 5.0, run: 3.0 },
    out_of_station: { walk: 10.0, run: 6.0 },
    same_platform: { walk: 2.0, run: 1.0 },
    hk_transfer: { walk: 30.0, run: 30.0 },
    hk_boarding: { walk: 45.0, run: 45.0 },
    border: { walk: 30.0, run: 30.0 },
    shuttle: { walk: 20.0, run: 20.0 },
  };

  function parseHHMM(value) {
    const parts = String(value).split(':');
    return parseInt(parts[0], 10) * 60 + parseInt(parts[1], 10);
  }

  function pyRoundInt(x) {
    const floor = Math.floor(x);
    const diff = x - floor;
    if (diff < 0.5) return floor;
    if (diff > 0.5) return floor + 1;
    return floor % 2 === 0 ? floor : floor + 1;
  }

  function pyRound(value, digits) {
    const factor = Math.pow(10, digits || 0);
    return pyRoundInt(value * factor) / factor;
  }

  function formatMinutes(value) {
    const rounded = pyRoundInt(value);
    const day = Math.floor(rounded / NIGHT);
    const minute = rounded - day * NIGHT;
    const text = String(Math.floor(minute / 60)).padStart(2, '0') + ':' + String(minute % 60).padStart(2, '0');
    return day ? `${text} (+${day}天)` : text;
  }

  function haversineKm(lat1, lon1, lat2, lon2) {
    const r = 6371.0088;
    const p1 = lat1 * Math.PI / 180;
    const p2 = lat2 * Math.PI / 180;
    const dp = (lat2 - lat1) * Math.PI / 180;
    const dl = (lon2 - lon1) * Math.PI / 180;
    const a = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
    return 2 * r * Math.asin(Math.sqrt(a));
  }

  function isPeak(t) {
    const minute = t % NIGHT;
    return (7 * 60 <= minute && minute < 9 * 60) || (17 * 60 <= minute && minute < 19 * 60);
  }

  function tripStarts(serviceStart, serviceEnd, peak, offpeak) {
    let t = parseHHMM(serviceStart);
    let end = parseHHMM(serviceEnd);
    if (end <= t) end += NIGHT;
    const starts = [];
    while (t <= end) {
      starts.push(t);
      t += isPeak(t) ? peak : offpeak;
    }
    return starts;
  }

  function bisectLeft(values, target) {
    let lo = 0;
    let hi = values.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (values[mid] < target) lo = mid + 1;
      else hi = mid;
    }
    return lo;
  }

  function median(values) {
    if (!values.length) return null;
    const sorted = values.slice().sort((a, b) => a - b);
    const mid = Math.floor(sorted.length / 2);
    if (sorted.length % 2) return sorted[mid];
    return (sorted[mid - 1] + sorted[mid]) / 2;
  }

  function defaultMinutes(transferType, fromIsMetro, toIsMetro, mode) {
    const normalized = TYPE_ALIASES[String(transferType || '').trim()] || 'in_station';
    let table;
    if (normalized === 'hk_boarding') table = DEFAULTS.hk_boarding;
    else if (normalized === 'hk_transfer') table = DEFAULTS.hk_transfer;
    else if (normalized === 'border') table = DEFAULTS.border;
    else if (normalized === 'shuttle') table = DEFAULTS.shuttle;
    else if (normalized === 'out_of_station') table = DEFAULTS.out_of_station;
    else if (normalized === 'same_platform') table = DEFAULTS.same_platform;
    else if (fromIsMetro && toIsMetro) table = DEFAULTS.in_station_metro;
    else if (fromIsMetro || toIsMetro) table = DEFAULTS.in_station_mixed;
    else table = DEFAULTS.in_station_rail;
    return Number(table[mode === 'run' ? 'run' : 'walk']);
  }

  function parseCsv(text) {
    const rows = [];
    let row = [];
    let field = '';
    let inQuotes = false;
    for (let i = 0; i < text.length; i += 1) {
      const ch = text[i];
      if (inQuotes) {
        if (ch === '"') {
          if (text[i + 1] === '"') {
            field += '"';
            i += 1;
          } else {
            inQuotes = false;
          }
        } else {
          field += ch;
        }
      } else if (ch === '"') {
        inQuotes = true;
      } else if (ch === ',') {
        row.push(field);
        field = '';
      } else if (ch === '\n') {
        row.push(field);
        rows.push(row);
        row = [];
        field = '';
      } else if (ch !== '\r') {
        field += ch;
      }
    }
    if (field.length || row.length) {
      row.push(field);
      rows.push(row);
    }
    return rows;
  }

  class TransferTimes {
    constructor(csvText) {
      this.entries = new Map();
      this.loadErrors = [];
      this._load(csvText || '');
    }

    static _number(value) {
      const text = String(value == null ? '' : value).trim();
      if (!text) return null;
      const number = Number(text);
      if (!Number.isFinite(number) || number <= 0) return null;
      return number;
    }

    _load(csvText) {
      const rows = parseCsv(csvText);
      if (!rows.length) return;
      const header = rows[0].map((x, i) => (i === 0 ? x.replace(/^\uFEFF/, '') : x).trim());
      const index = new Map(header.map((name, i) => [name, i]));
      const grouped = new Map();
      for (let rowIndex = 1; rowIndex < rows.length; rowIndex += 1) {
        const row = rows[rowIndex];
        if (!row.length || row.every((cell) => !String(cell).trim())) continue;
        const get = (name) => {
          const i = index.get(name);
          return i == null || row[i] == null ? '' : String(row[i]).trim();
        };
        const stationA = get('from_station');
        const stationB = get('to_station');
        const lineA = get('from_line');
        const lineB = get('to_line');
        if (!(stationA && stationB && lineA && lineB)) {
          this.loadErrors.push(`line ${rowIndex + 1}: missing station/line field`);
          continue;
        }
        const walk = TransferTimes._number(get('walk_minutes'));
        const run = TransferTimes._number(get('run_minutes'));
        if (walk == null && run == null) {
          this.loadErrors.push(`line ${rowIndex + 1}: no numeric walk/run time`);
          continue;
        }
        const key = [stationA, stationB, lineA, lineB].join(SEP);
        if (!grouped.has(key)) grouped.set(key, []);
        grouped.get(key).push({
          walk,
          run,
          type: TYPE_ALIASES[get('transfer_type')] || 'in_station',
          source: get('source') || '未注明',
          note: get('note'),
        });
      }
      for (const [key, rowsForKey] of grouped.entries()) {
        const measurement = { walk: [], run: [], transferType: 'in_station', sources: [], notes: [] };
        for (const row of rowsForKey) {
          if (row.walk != null) measurement.walk.push(row.walk);
          if (row.run != null) measurement.run.push(row.run);
          if (row.source && !measurement.sources.includes(row.source)) measurement.sources.push(row.source);
          if (row.note && !measurement.notes.includes(row.note)) measurement.notes.push(row.note);
          measurement.transferType = row.type;
        }
        this.entries.set(key, measurement);
      }
    }

    static _tokens(lineName, categories) {
      const tokens = [lineName];
      for (const category of categories || []) {
        if (category && !tokens.includes(category)) tokens.push(category);
      }
      return tokens;
    }

    static _candidateKeys(fromTokens, toTokens) {
      const exactFrom = fromTokens[0];
      const exactTo = toTokens[0];
      const keys = [[exactFrom, exactTo]];
      for (const toToken of toTokens.slice(1)) keys.push([exactFrom, toToken]);
      for (const fromToken of fromTokens.slice(1)) keys.push([fromToken, exactTo]);
      for (const fromToken of fromTokens.slice(1)) {
        for (const toToken of toTokens.slice(1)) keys.push([fromToken, toToken]);
      }
      const seen = new Set();
      const unique = [];
      for (const key of keys) {
        const id = key[0] + SEP + key[1];
        if (!seen.has(id)) {
          seen.add(id);
          unique.push(key);
        }
      }
      return unique;
    }

    lookup(fromStation, toStation, fromLineName, toLineName, fromCategories, toCategories, transferType, mode) {
      const fromTokens = TransferTimes._tokens(fromLineName, fromCategories);
      const toTokens = TransferTimes._tokens(toLineName, toCategories);
      for (const [fromToken, toToken] of TransferTimes._candidateKeys(fromTokens, toTokens)) {
        const measurement = this.entries.get([fromStation, toStation, fromToken, toToken].join(SEP));
        if (!measurement) continue;
        const values = mode === 'run' ? measurement.run : measurement.walk;
        if (values.length) {
          return [
            Number(median(values)),
            measurement.sources.join(' / ') || '实测',
            measurement.notes.join('；'),
          ];
        }
        break;
      }
      const fromIsMetro = (fromCategories || []).includes('地铁');
      const toIsMetro = (toCategories || []).includes('地铁');
      return [defaultMinutes(transferType, fromIsMetro, toIsMetro, mode), '默认', ''];
    }
  }

  class MetroPattern {
    constructor(options) {
      Object.assign(this, options);
    }

    static build({ line, patternId, direction, stops, distances, loop, stations }) {
      const edgeTimes = [];
      const n = stops.length;
      for (let i = 0; i < distances.length; i += 1) {
        const a = stations.get(stops[i]);
        const b = stations.get(stops[(i + 1) % n]);
        let dist = distances[i];
        if (dist == null) {
          dist = haversineKm(a.lat_wgs84, a.lon_wgs84, b.lat_wgs84, b.lon_wgs84) * 1.15;
        }
        edgeTimes.push(Math.max(1.0, Number(dist) / Number(line.avg_speed_kmh == null ? 36 : line.avg_speed_kmh) * 60.0 + DWELL_MIN));
      }
      const arr = new Array(n).fill(0.0);
      const dep = new Array(n).fill(0.0);
      let cycleArrival = null;
      if (loop) {
        dep[0] = 0.0;
        arr[0] = 0.0;
        for (let i = 1; i < n; i += 1) {
          arr[i] = dep[i - 1] + edgeTimes[i - 1];
          dep[i] = arr[i] + DWELL_MIN;
        }
        cycleArrival = dep[n - 1] + edgeTimes[n - 1];
      } else {
        dep[0] = 0.0;
        arr[0] = 0.0;
        for (let i = 1; i < n; i += 1) {
          arr[i] = dep[i - 1] + edgeTimes[i - 1];
          dep[i] = i < n - 1 ? arr[i] + DWELL_MIN : arr[i];
        }
      }
      const serviceStart = line.service_start || '06:00';
      const serviceEnd = line.service_end || '23:00';
      const peak = Number(line.headway_peak_min == null ? 6 : line.headway_peak_min);
      const offpeak = Number(line.headway_offpeak_min == null ? 8 : line.headway_offpeak_min);
      return new MetroPattern({
        lineId: line.id,
        lineName: line.name,
        color: line.color || '#64748b',
        patternId,
        direction,
        stops,
        loop,
        avgSpeed: Number(line.avg_speed_kmh == null ? 36 : line.avg_speed_kmh),
        serviceStart,
        serviceEnd,
        peakHeadway: peak,
        offpeakHeadway: offpeak,
        arrOffsets: arr,
        depOffsets: dep,
        cycleArrival,
        tripStarts: tripStarts(serviceStart, serviceEnd, peak, offpeak),
      });
    }

    nextDeparture(index, ready) {
      const offset = this.depOffsets[index];
      const i = bisectLeft(this.tripStarts, ready - offset);
      if (i >= this.tripStarts.length) return null;
      const tripStart = this.tripStarts[i];
      return { tripStart, depTime: tripStart + offset };
    }

    downstream(index, tripStart, callback) {
      const n = this.stops.length;
      if (!this.loop) {
        for (let j = index + 1; j < n; j += 1) callback(j, tripStart + this.arrOffsets[j]);
        return;
      }
      for (let j = index + 1; j < n; j += 1) callback(j, tripStart + this.arrOffsets[j]);
      if (this.cycleArrival != null) {
        for (let j = 0; j < index; j += 1) callback(j, tripStart + this.cycleArrival + this.arrOffsets[j]);
      }
    }
  }

  class MinHeap {
    constructor() {
      this.items = [];
    }

    get size() {
      return this.items.length;
    }

    static compare(a, b) {
      if (a.time !== b.time) return a.time - b.time;
      if (a.kind !== b.kind) return a.kind < b.kind ? -1 : 1;
      if (a.sid !== b.sid) return a.sid < b.sid ? -1 : 1;
      if (a.lid !== b.lid) return a.lid < b.lid ? -1 : 1;
      return 0;
    }

    push(item) {
      this.items.push(item);
      let i = this.items.length - 1;
      while (i > 0) {
        const parent = (i - 1) >> 1;
        if (MinHeap.compare(this.items[parent], this.items[i]) <= 0) break;
        [this.items[parent], this.items[i]] = [this.items[i], this.items[parent]];
        i = parent;
      }
    }

    pop() {
      if (!this.items.length) return null;
      const top = this.items[0];
      const last = this.items.pop();
      if (this.items.length) {
        this.items[0] = last;
        let i = 0;
        for (;;) {
          const left = i * 2 + 1;
          const right = left + 1;
          let best = i;
          if (left < this.items.length && MinHeap.compare(this.items[left], this.items[best]) < 0) best = left;
          if (right < this.items.length && MinHeap.compare(this.items[right], this.items[best]) < 0) best = right;
          if (best === i) break;
          [this.items[best], this.items[i]] = [this.items[i], this.items[best]];
          i = best;
        }
      }
      return top;
    }
  }

  class JourneyRouter {
    constructor(network, trips, transferCsvText) {
      if (!network || !Array.isArray(network.stations)) throw new Error('network data is required');
      this.network = network;
      this.trips = Array.isArray(trips) ? trips : [];
      this.stations = new Map(network.stations.map((s) => [s.id, s]));
      this.railStations = new Set(network.stations.filter((s) => s.kind === 'intercity').map((s) => s.id));
      this.metroStations = new Set(network.stations.filter((s) => s.kind === 'metro').map((s) => s.id));
      this.intercityLines = new Map((network.intercity_lines || []).map((line) => [line.id, line]));
      this.metroLines = new Map((network.metro_lines || []).map((line) => [line.id, line]));
      this.transferTimes = new TransferTimes(transferCsvText);
      this.serviceDate = network.meta && network.meta.effective_date ? network.meta.effective_date : '';

      this.lineMeta = new Map();
      for (const line of network.metro_lines || []) {
        this.lineMeta.set(line.id, {
          name: line.name,
          service_class: 'metro',
          color: line.color || '#64748b',
          is_metro: true,
        });
      }
      for (const line of network.intercity_lines || []) {
        this.lineMeta.set(line.id, {
          name: line.name,
          service_class: line.service_class || 'ticket_12306',
          color: line.color || '#b91c1c',
          is_metro: false,
          hk_g: Boolean(line.hk_g),
        });
      }
      for (const [id, meta] of Object.entries(SYNTHETIC_LINES)) this.lineMeta.set(id, meta);
      this.hkWestKowloon = 'rail:香港西九龙';

      this.links = new Map();
      for (const tr of network.transfers || []) {
        const a = tr.from;
        const b = tr.to;
        const ttype = tr.transfer_type || 'in_station';
        if (!this.links.has(a)) this.links.set(a, []);
        if (!this.links.has(b)) this.links.set(b, []);
        this.links.get(a).push({ other: b, ttype });
        this.links.get(b).push({ other: a, ttype });
      }

      this.linesAtStation = new Map();
      this.metroPatterns = [];
      this.metroAt = new Map();
      this.railRefs = new Map();
      this.tripSegmentLines = new Map();

      this._buildMetroPatterns();
      this._buildIntercityServices(this.trips);
    }

    static pairKey(a, b) {
      return a + SEP + b;
    }

    static nodeKey(kind, sid, lid) {
      return kind + SEP + sid + SEP + lid;
    }

    _addLineAt(stationId, lineId) {
      if (!this.linesAtStation.has(stationId)) this.linesAtStation.set(stationId, new Set());
      this.linesAtStation.get(stationId).add(lineId);
    }

    _buildMetroPatterns() {
      for (const line of this.network.metro_lines || []) {
        for (const p of line.patterns || []) {
          const stops = p.stop_ids;
          const names = p.station_names;
          const loop = Boolean(p.loop);
          const distances = p.distances_km || new Array(stops.length - (loop ? 0 : 1)).fill(null);
          const main = MetroPattern.build({
            line,
            patternId: p.id,
            direction: p.direction,
            stops,
            distances,
            loop,
            stations: this.stations,
          });
          this.metroPatterns.push(main);
          for (let idx = 0; idx < main.stops.length; idx += 1) {
            const sid = main.stops[idx];
            this._addLineAt(sid, line.id);
            const key = JourneyRouter.pairKey(sid, line.id);
            if (!this.metroAt.has(key)) this.metroAt.set(key, []);
            this.metroAt.get(key).push({ pattern: main, idx });
          }
          if (!loop) {
            const reversedDistances = distances.slice().reverse();
            const reversedStops = stops.slice().reverse();
            const revPattern = MetroPattern.build({
              line,
              patternId: `${p.id}_rev`,
              direction: `${names[names.length - 1]} → ${names[0]}`,
              stops: reversedStops,
              distances: reversedDistances,
              loop: false,
              stations: this.stations,
            });
            this.metroPatterns.push(revPattern);
            for (let idx = 0; idx < revPattern.stops.length; idx += 1) {
              const sid = revPattern.stops[idx];
              this._addLineAt(sid, line.id);
              const key = JourneyRouter.pairKey(sid, line.id);
              if (!this.metroAt.has(key)) this.metroAt.set(key, []);
              this.metroAt.get(key).push({ pattern: revPattern, idx });
            }
          }
        }
      }
    }

    _segmentLineMap() {
      const mapping = new Map();
      for (const line of this.network.intercity_lines || []) {
        const stationNames = line.stations || [];
        for (let i = 0; i < stationNames.length; i += 1) {
          const a = stationNames[i];
          for (let j = i + 1; j < stationNames.length; j += 1) {
            const b = stationNames[j];
            const ab = JourneyRouter.pairKey(a, b);
            const ba = JourneyRouter.pairKey(b, a);
            if (!mapping.has(ab)) mapping.set(ab, line.id);
            if (!mapping.has(ba)) mapping.set(ba, line.id);
          }
        }
      }
      return mapping;
    }

    _buildIntercityServices(trips) {
      this.trips = trips;
      this.tripByCode = new Map(trips.map((trip) => [trip.train_code, trip]));
      const segmentLineMap = this._segmentLineMap();
      for (let ti = 0; ti < trips.length; ti += 1) {
        const trip = trips[ti];
        const stops = trip.stops;
        const fallback = trip.service_class === 'bus_intercity' ? 'ic:connector_bus' : 'ic:connector_ticket';
        const declared = (trip.line_ids || []).filter((lid) => this.intercityLines.has(lid));
        const segLines = [];
        for (let i = 0; i + 1 < stops.length; i += 1) {
          const a = stops[i];
          const b = stops[i + 1];
          let lineId = null;
          for (const lid of declared) {
            const names = (this.intercityLines.get(lid) || {}).stations || [];
            if (names.includes(a.station_name) && names.includes(b.station_name)) {
              lineId = lid;
              break;
            }
          }
          if (!lineId) lineId = segmentLineMap.get(JourneyRouter.pairKey(a.station_name, b.station_name));
          segLines.push(lineId || fallback);
        }
        this.tripSegmentLines.set(trip.train_code, segLines);
        for (let i = 0; i < segLines.length; i += 1) {
          const lid = segLines[i];
          const a = stops[i].station_id;
          const b = stops[i + 1].station_id;
          this._addLineAt(a, lid);
          this._addLineAt(b, lid);
          const dep = stops[i].dep;
          if (dep != null) {
            const key = JourneyRouter.pairKey(a, lid);
            if (!this.railRefs.has(key)) this.railRefs.set(key, []);
            this.railRefs.get(key).push({ dep: Number(dep), ti, idx: i });
          }
        }
      }
      for (const refs of this.railRefs.values()) refs.sort((a, b) => a.dep - b.dep);
    }

    _lineCategories(lineId) {
      const meta = this.lineMeta.get(lineId) || { service_class: 'ticket_12306', is_metro: false };
      if (meta.is_metro) return ['地铁'];
      if (meta.service_class === 'bus_intercity') return ['广州城际', '公交化城际', '城际'];
      return ['国铁', '仅12306', '城际'];
    }

    _lineName(lineId) {
      if (!lineId) return '';
      return (this.lineMeta.get(lineId) || {}).name || '';
    }

    _hkTransferType(fromSid, toSid, fromLid, toLid) {
      const fromMeta = this.lineMeta.get(fromLid) || {};
      const toMeta = this.lineMeta.get(toLid) || {};
      if (toSid === this.hkWestKowloon && toMeta.hk_g) return 'in_station';
      if (fromSid === this.hkWestKowloon && fromMeta.hk_g && toMeta.hk_g) return 'in_station';
      if (fromSid === this.hkWestKowloon && fromMeta.hk_g && !toMeta.hk_g) return 'hk_transfer';
      if (fromMeta.hk_g || toMeta.hk_g) return 'hk_transfer';
      return 'in_station';
    }

    _transferTime(fromSid, toSid, fromLid, toLid, transferType, mode) {
      const fromMeta = this.lineMeta.get(fromLid);
      const toMeta = this.lineMeta.get(toLid);
      return this.transferTimes.lookup(
        this.stations.get(fromSid).name,
        this.stations.get(toSid).name,
        fromMeta.name,
        toMeta.name,
        this._lineCategories(fromLid),
        this._lineCategories(toLid),
        transferType,
        mode,
      );
    }

    _initialWalkTime(originSid, otherSid, toLid, transferType, mode) {
      const fromName = this.metroStations.has(originSid) ? '地铁' : '城际';
      const toMeta = this.lineMeta.get(toLid);
      return this.transferTimes.lookup(
        this.stations.get(originSid).name,
        this.stations.get(otherSid).name,
        fromName,
        toMeta.name,
        [fromName],
        this._lineCategories(toLid),
        transferType,
        mode,
      );
    }

    _stationBrief(sid) {
      const s = this.stations.get(sid);
      return { id: sid, name: s.name, city: s.city, kind: s.kind };
    }

    _emptyJourney(origin, destination, departureTime, mode) {
      return {
        origin: this._stationBrief(origin),
        destination: this._stationBrief(destination),
        departure_time: departureTime,
        arrival_time: departureTime,
        duration_min: 0.0,
        transfers: 0,
        transfer_mode: mode,
        service_date: this.serviceDate,
        legs: [],
      };
    }

    _sortedLinesAt(stationId) {
      const set = this.linesAtStation.get(stationId);
      return set ? Array.from(set).sort() : [];
    }

    plan(origin, destination, departureTime, transferMode) {
      const mode = transferMode || 'walk';
      if (!this.stations.has(origin) || !this.stations.has(destination)) throw new Error('unknown station');
      if (mode !== 'walk' && mode !== 'run') throw new Error("transfer_mode must be 'walk' or 'run'");
      if (origin === destination) return this._emptyJourney(origin, destination, departureTime, mode);

      const startMin = parseHHMM(departureTime);
      const startKey = JourneyRouter.nodeKey('O', origin, '');
      const dist = new Map([[startKey, startMin]]);
      const prev = new Map();
      const heap = new MinHeap();

      const relax = (kind, sid, lid, time, parentKey, action) => {
        const key = JourneyRouter.nodeKey(kind, sid, lid);
        const old = dist.get(key);
        if (old === undefined || time < old - 1e-9) {
          dist.set(key, time);
          prev.set(key, { parentKey, action });
          heap.push({ time, kind, sid, lid });
        }
      };

      for (const lid of this._sortedLinesAt(origin)) {
        relax('R', origin, lid, startMin, startKey, { type: 'start' });
      }

      for (const link of this.links.get(origin) || []) {
        for (const toLid of this._sortedLinesAt(link.other)) {
          const [minutes, source, note] = this._initialWalkTime(origin, link.other, toLid, link.ttype, mode);
          relax('R', link.other, toLid, startMin + minutes, startKey, {
            type: 'walk',
            from: origin,
            to: link.other,
            minutes,
            from_line: null,
            to_line: toLid,
            transfer_type: link.ttype,
            source,
            note,
          });
        }
      }

      while (heap.size) {
        const node = heap.pop();
        if (!node) break;
        const { time, kind, sid, lid } = node;
        const key = JourneyRouter.nodeKey(kind, sid, lid);
        if (time > dist.get(key) + 1e-9) continue;

        if (kind === 'R') {
          const meta = this.lineMeta.get(lid);
          if (meta && meta.is_metro) {
            const pairs = this.metroAt.get(JourneyRouter.pairKey(sid, lid)) || [];
            for (const { pattern, idx } of pairs) {
              const nxt = pattern.nextDeparture(idx, time);
              if (!nxt) continue;
              if (nxt.depTime < time - 1e-9) continue;
              pattern.downstream(idx, nxt.tripStart, (j, arrival) => {
                const stId = pattern.stops[j];
                let stopIds;
                if (j >= idx) stopIds = pattern.stops.slice(idx, j + 1);
                else stopIds = pattern.stops.slice(idx).concat(pattern.stops.slice(0, j + 1));
                const stops = stopIds.map((id) => this.stations.get(id).name);
                relax('S', stId, pattern.lineId, arrival, key, {
                  type: 'ride',
                  mode: 'metro',
                  line_id: pattern.lineId,
                  line_name: pattern.lineName,
                  service_class: 'metro',
                  color: pattern.color,
                  trip_code: pattern.patternId,
                  from: sid,
                  to: stId,
                  depart: nxt.depTime,
                  arrive: arrival,
                  board_ready: time,
                  stops,
                  stop_ids: stopIds,
                });
              });
            }
          } else if (meta) {
            const ready = time + (sid === this.hkWestKowloon && meta.hk_g ? 45.0 : 0.0);
            const refs = this.railRefs.get(JourneyRouter.pairKey(sid, lid)) || [];
            for (const ref of refs) {
              if (ref.dep < ready - 1e-9) continue;
              const trip = this.trips[ref.ti];
              const stops = trip.stops;
              const segLines = this.tripSegmentLines.get(trip.train_code);
              for (let j = ref.idx + 1; j < stops.length; j += 1) {
                const st = stops[j];
                const arrival = st.arr;
                const arrivalLine = segLines[j - 1];
                const routeStops = stops.slice(ref.idx, j + 1).map((x) => x.station_name);
                const stopIds = stops.slice(ref.idx, j + 1).map((x) => x.station_id);
                relax('S', st.station_id, arrivalLine, arrival, key, {
                  type: 'ride',
                  mode: 'intercity',
                  line_id: lid,
                  line_name: meta.name,
                  service_class: meta.service_class,
                  color: meta.color,
                  trip_code: trip.train_code,
                  from: sid,
                  to: st.station_id,
                  depart: ref.dep,
                  arrive: arrival,
                  board_ready: time,
                  stops: routeStops,
                  stop_ids: stopIds,
                });
              }
            }
          }
        } else {
          for (const toLid of this._sortedLinesAt(sid)) {
            const transferType = this._hkTransferType(sid, sid, lid, toLid);
            const [minutes, source, note] = this._transferTime(sid, sid, lid, toLid, transferType, mode);
            relax('R', sid, toLid, time + minutes, key, {
              type: 'transfer',
              station_id: sid,
              minutes,
              from_line: lid,
              to_line: toLid,
              transfer_type: transferType,
              source,
              note,
            });
          }
          for (const link of this.links.get(sid) || []) {
            for (const toLid of this._sortedLinesAt(link.other)) {
              let transferType = this._hkTransferType(sid, link.other, lid, toLid);
              if (transferType === 'in_station') transferType = link.ttype;
              const [minutes, source, note] = this._transferTime(sid, link.other, lid, toLid, transferType, mode);
              relax('R', link.other, toLid, time + minutes, key, {
                type: 'walk',
                from: sid,
                to: link.other,
                minutes,
                from_line: lid,
                to_line: toLid,
                transfer_type: transferType,
                source,
                note,
              });
            }
          }
        }
      }

      const candidates = [];
      for (const lid of this._sortedLinesAt(destination)) {
        for (const kind of ['S', 'R']) {
          const nodeKey = JourneyRouter.nodeKey(kind, destination, lid);
          if (dist.has(nodeKey)) candidates.push({ arrival: dist.get(nodeKey), key: nodeKey });
        }
      }
      if (!candidates.length) throw new Error('no journey found');
      let final = candidates[0];
      for (let i = 1; i < candidates.length; i += 1) {
        if (candidates[i].arrival < final.arrival) final = candidates[i];
      }

      const actions = [];
      let nodeKey = final.key;
      while (nodeKey !== startKey) {
        const entry = prev.get(nodeKey);
        if (!entry) break;
        actions.push(entry.action);
        nodeKey = entry.parentKey;
      }
      actions.reverse();
      const filteredActions = actions.filter((a) => a.type !== 'start');

      const legs = [];
      for (const action of filteredActions) {
        if (action.type === 'ride') {
          legs.push({
            type: 'ride',
            mode: action.mode,
            line_id: action.line_id,
            line_name: action.line_name,
            service_class: action.service_class || 'metro',
            color: action.color,
            trip_code: action.trip_code,
            from: this._stationBrief(action.from),
            to: this._stationBrief(action.to),
            depart: formatMinutes(action.depart),
            arrive: formatMinutes(action.arrive),
            wait_min: pyRound(Math.max(0.0, action.depart - action.board_ready), 1),
            stops: action.stops,
            stop_ids: action.stop_ids || [action.from, action.to],
          });
        } else if (action.type === 'transfer') {
          legs.push({
            type: 'transfer',
            mode: 'transfer',
            station: this._stationBrief(action.station_id),
            minutes: pyRound(action.minutes, 1),
            from_line: this._lineName(action.from_line),
            to_line: this._lineName(action.to_line),
            transfer_type: action.transfer_type || 'in_station',
            source: action.source || '默认',
            note: action.note || '',
          });
        } else {
          legs.push({
            type: 'walk',
            mode: 'walk',
            from: this._stationBrief(action.from),
            to: this._stationBrief(action.to),
            minutes: pyRound(action.minutes, 1),
            from_line: this._lineName(action.from_line),
            to_line: this._lineName(action.to_line),
            transfer_type: action.transfer_type || 'in_station',
            source: action.source || '默认',
            note: action.note || '',
          });
        }
      }

      const merged = [];
      for (const leg of legs) {
        const last = merged[merged.length - 1];
        if (last && last.type === 'transfer' && leg.type === 'walk' && last.station.id === leg.from.id) {
          merged[merged.length - 1] = {
            type: 'transfer',
            mode: 'walk+transfer',
            station: last.station,
            to: leg.to,
            minutes: pyRound(last.minutes + leg.minutes, 1),
            from_line: last.from_line || '',
            to_line: leg.to_line || '',
            transfer_type: leg.transfer_type || 'in_station',
            source: leg.source || '默认',
            note: leg.note || '',
          };
        } else if (last && last.type === 'walk' && leg.type === 'walk' && last.to.id === leg.from.id) {
          merged[merged.length - 1] = {
            type: 'walk',
            mode: 'walk',
            from: last.from,
            to: leg.to,
            minutes: pyRound(last.minutes + leg.minutes, 1),
            from_line: last.from_line || '',
            to_line: leg.to_line || '',
            transfer_type: leg.transfer_type || 'in_station',
            source: leg.source || '默认',
            note: leg.note || '',
          };
        } else {
          merged.push(leg);
        }
      }

      const rides = merged.filter((leg) => leg.type === 'ride');
      const boardingBuffer = rides.some(
        (ride) => ride.from.id === this.hkWestKowloon && (this.lineMeta.get(ride.line_id) || {}).hk_g,
      )
        ? 45.0
        : 0.0;
      return {
        origin: this._stationBrief(origin),
        destination: this._stationBrief(destination),
        departure_time: departureTime,
        arrival_time: formatMinutes(final.arrival),
        duration_min: pyRound(final.arrival - startMin, 1),
        transfers: Math.max(0, rides.length - 1),
        transfer_mode: mode,
        boarding_buffer_min: boardingBuffer || 0,
        service_date: this.serviceDate,
        legs: merged,
      };
    }

    planArriveBy(origin, destination, arrivalTime, transferMode) {
      const mode = transferMode || 'walk';
      if (!this.stations.has(origin) || !this.stations.has(destination)) throw new Error('unknown station');
      if (mode !== 'walk' && mode !== 'run') throw new Error("transfer_mode must be 'walk' or 'run'");
      const deadline = parseHHMM(arrivalTime);
      let low = 0;
      let high = deadline;
      let best = null;
      let bestDeparture = 0;
      while (low <= high) {
        const mid = Math.floor((low + high) / 2);
        let journey;
        try {
          journey = this.plan(origin, destination, formatMinutes(mid), mode);
        } catch (err) {
          high = mid - 1;
          continue;
        }
        const arrival = mid + journey.duration_min;
        if (arrival <= deadline + 1e-6) {
          best = journey;
          bestDeparture = mid;
          low = mid + 1;
        } else {
          high = mid - 1;
        }
      }
      if (!best) throw new Error('no journey found by this arrival time');
      best.departure_time = formatMinutes(bestDeparture);
      best.time_mode = 'arrive';
      best.arrive_by = arrivalTime;
      return best;
    }
  }

  return {
    JourneyRouter,
    TransferTimes,
    MetroPattern,
    parseHHMM,
    formatMinutes,
    defaultMinutes,
    SYNTHETIC_LINES,
  };
});
