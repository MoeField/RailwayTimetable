/* Timetable-derived intercity train positions.
 *
 * Positions are interpolated along each trip's stop sequence using the
 * scheduled arrival/departure minutes.  This is not real-time tracking: it is
 * a deterministic estimate from the timetable, useful for showing where
 * trains are expected to be at a chosen minute of the service day.
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.TrainPositions = factory();
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const SEP = '\u0001';
  const SYNTHETIC = {
    'ic:connector_bus': { name: '广州城际（连接段）', color: '#6a994e' },
    'ic:connector_ticket': { name: '国铁城际（连接段）', color: '#b91c1c' },
  };

  function pairKey(a, b) {
    return a + SEP + b;
  }

  function clamp(value, lo, hi) {
    return Math.max(lo, Math.min(hi, value));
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

  function formatMinutes(value) {
    const rounded = Math.round(value);
    const hh = Math.floor(rounded / 60) % 24;
    const mm = ((rounded % 60) + 60) % 60;
    return String(hh).padStart(2, '0') + ':' + String(mm).padStart(2, '0');
  }

  class TrainPositions {
    constructor(network, trips) {
      this.network = network;
      this.trips = Array.isArray(trips) ? trips : [];
      this.stations = new Map((network.stations || []).map((s) => [s.id, s]));
      this.railByName = new Map(
        (network.stations || []).filter((s) => s.kind === 'intercity').map((s) => [s.name, s])
      );
      this.lines = new Map((network.intercity_lines || []).map((line) => [line.id, line]));
      this.segmentLineMap = new Map();
      this.stationAdjacency = new Map();
      for (const line of network.intercity_lines || []) {
        const names = line.stations || [];
        for (let i = 0; i < names.length; i += 1) {
          if (i + 1 < names.length) {
            const a = names[i];
            const b = names[i + 1];
            if (!this.stationAdjacency.has(a)) this.stationAdjacency.set(a, []);
            if (!this.stationAdjacency.has(b)) this.stationAdjacency.set(b, []);
            this.stationAdjacency.get(a).push({ to: b, lineId: line.id });
            this.stationAdjacency.get(b).push({ to: a, lineId: line.id });
          }
          for (let j = i + 1; j < names.length; j += 1) {
            const a = names[i];
            const b = names[j];
            if (!this.segmentLineMap.has(pairKey(a, b))) this.segmentLineMap.set(pairKey(a, b), line.id);
            if (!this.segmentLineMap.has(pairKey(b, a))) this.segmentLineMap.set(pairKey(b, a), line.id);
          }
        }
      }
      this.connectorPathCache = new Map();
      this.tripLines = new Map();
      for (const trip of this.trips) {
        const stops = trip.stops || [];
        const fallback = trip.service_class === 'bus_intercity' ? 'ic:connector_bus' : 'ic:connector_ticket';
        const declared = (trip.line_ids || []).filter((lid) => this.lines.has(lid));
        const ids = [];
        for (let i = 0; i + 1 < stops.length; i += 1) {
          const a = stops[i].station_name;
          const b = stops[i + 1].station_name;
          let lineId = null;
          for (const lid of declared) {
            const names = (this.lines.get(lid) || {}).stations || [];
            if (names.includes(a) && names.includes(b)) {
              lineId = lid;
              break;
            }
          }
          ids.push(lineId || this.segmentLineMap.get(pairKey(a, b)) || fallback);
        }
        this.tripLines.set(trip.train_code, ids);
      }
    }

    _station(stop) {
      return this.stations.get(stop.station_id);
    }

    _brief(stop) {
      const s = this._station(stop);
      return { id: s.id, name: s.name, city: s.city, kind: s.kind };
    }

    _lineInfo(lineId, serviceClass) {
      if (lineId && this.lines.has(lineId)) {
        const line = this.lines.get(lineId);
        return { lineId, lineName: line.name, color: line.color || '#334155' };
      }
      const synthetic = SYNTHETIC[lineId] || {};
      const fallbackColor = serviceClass === 'bus_intercity' ? '#047857' : '#b91c1c';
      return {
        lineId,
        lineName: synthetic.name || (serviceClass === 'bus_intercity' ? '广州城际' : '国铁城际'),
        color: synthetic.color || fallbackColor,
      };
    }

    _base(trip, stops, lineId, segmentIndex, index) {
      const info = this._lineInfo(lineId, trip.service_class);
      const first = stops[0];
      const last = stops[stops.length - 1];
      return {
        tripCode: trip.train_code,
        serviceClass: trip.service_class,
        line_id: info.lineId,
        lineName: info.lineName,
        color: info.color,
        route: `${first.station_name} → ${last.station_name}`,
        nextStation: this._brief(stops[index + 1]),
        eta_min: stops[index + 1].arr,
        eta: formatMinutes(stops[index + 1].arr),
        segmentIndex,
      };
    }

    _atStation(trip, stops, index, lineIds) {
      const stop = stops[index];
      const station = this._station(stop);
      const lineId = lineIds[index];
      const data = this._base(trip, stops, lineId, index, index);
      return {
        ...data,
        status: 'dwelling',
        lat: station.lat_gcj02,
        lon: station.lon_gcj02,
        from: this._brief(stop),
        to: this._brief(stops[index + 1]),
        progress: 0,
      };
    }

    _inferConnectorPath(fromName, toName) {
      const key = pairKey(fromName, toName);
      if (this.connectorPathCache.has(key)) return this.connectorPathCache.get(key);
      const queue = [{ station: fromName, stations: [fromName], lineIds: [] }];
      const seen = new Set([fromName]);
      let result = null;
      while (queue.length) {
        const current = queue.shift();
        if (current.station === toName) {
          result = { stations: current.stations, lineIds: current.lineIds };
          break;
        }
        for (const edge of this.stationAdjacency.get(current.station) || []) {
          if (seen.has(edge.to)) continue;
          seen.add(edge.to);
          queue.push({
            station: edge.to,
            stations: current.stations.concat(edge.to),
            lineIds: current.lineIds.concat(edge.lineId),
          });
        }
      }
      this.connectorPathCache.set(key, result);
      return result;
    }

    _projectAlongPath(names, progress) {
      const points = names.map((name) => this.railByName.get(name)).filter(Boolean);
      if (points.length < 2) return null;
      const cumulative = [0];
      for (let i = 1; i < points.length; i += 1) {
        cumulative.push(
          cumulative[i - 1] +
            haversineKm(points[i - 1].lat_gcj02, points[i - 1].lon_gcj02, points[i].lat_gcj02, points[i].lon_gcj02)
        );
      }
      const total = cumulative[cumulative.length - 1];
      if (total <= 0) return null;
      const target = clamp(progress, 0, 1) * total;
      let segment = 1;
      while (segment < cumulative.length - 1 && cumulative[segment] < target) segment += 1;
      const startDistance = cumulative[segment - 1];
      const segmentDistance = cumulative[segment] - startDistance;
      const fraction = segmentDistance > 0 ? clamp((target - startDistance) / segmentDistance, 0, 1) : 0;
      const a = points[segment - 1];
      const b = points[segment];
      return {
        lat: a.lat_gcj02 + (b.lat_gcj02 - a.lat_gcj02) * fraction,
        lon: a.lon_gcj02 + (b.lon_gcj02 - a.lon_gcj02) * fraction,
      };
    }

    _projectAlongLine(lineId, fromName, toName, progress) {
      const line = this.lines.get(lineId);
      if (!line || !Array.isArray(line.stations)) return null;
      const fromIndex = line.stations.indexOf(fromName);
      const toIndex = line.stations.indexOf(toName);
      if (fromIndex < 0 || toIndex < 0 || fromIndex === toIndex) return null;
      const names = [];
      if (fromIndex < toIndex) {
        for (let i = fromIndex; i <= toIndex; i += 1) names.push(line.stations[i]);
      } else {
        for (let i = fromIndex; i >= toIndex; i -= 1) names.push(line.stations[i]);
      }
      return this._projectAlongPath(names, progress);
    }

    _onSegment(trip, stops, index, lineIds, minutes) {
      const a = this._station(stops[index]);
      const b = this._station(stops[index + 1]);
      const dep = Number(stops[index].dep);
      const arr = Number(stops[index + 1].arr);
      const duration = arr - dep;
      const progress = duration > 0 ? clamp((minutes - dep) / duration, 0, 1) : 1;
      const lineId = lineIds[index];
      const fromName = stops[index].station_name;
      const toName = stops[index + 1].station_name;
      let projected = this._projectAlongLine(lineId, fromName, toName, progress);
      let inferredLineName = null;
      if (!projected && (!this.lines.has(lineId) || lineId.startsWith('ic:connector'))) {
        const path = this._inferConnectorPath(fromName, toName);
        if (path) {
          projected = this._projectAlongPath(path.stations, progress);
          const names = [];
          for (const id of path.lineIds) {
            const name = this.lines.get(id) && this.lines.get(id).name;
            if (name && !names.includes(name)) names.push(name);
          }
          if (names.length) inferredLineName = names.join(' → ');
        }
      }
      const data = this._base(trip, stops, lineId, index, index);
      if (inferredLineName) data.lineName = inferredLineName;
      return {
        ...data,
        status: progress >= 1 ? 'arriving' : 'moving',
        lat: projected
          ? projected.lat
          : a.lat_gcj02 + (b.lat_gcj02 - a.lat_gcj02) * progress,
        lon: projected
          ? projected.lon
          : a.lon_gcj02 + (b.lon_gcj02 - a.lon_gcj02) * progress,
        from: this._brief(stops[index]),
        to: this._brief(stops[index + 1]),
        progress,
      };
    }

    /**
     * Return all trains expected to be in service at the given minute of day.
     * @param {number} minutes minutes since 00:00
     */
    positionsAt(minutes) {
      const out = [];
      for (const trip of this.trips) {
        const stops = trip.stops || [];
        if (stops.length < 2) continue;
        const firstDep = stops[0].dep == null ? stops[0].arr : stops[0].dep;
        const lastArr = stops[stops.length - 1].arr;
        if (minutes < firstDep - 1e-9 || minutes > lastArr + 1e-9) continue;
        const lineIds = this.tripLines.get(trip.train_code) || [];
        let found = null;
        for (let i = 0; i + 1 < stops.length; i += 1) {
          const dep = stops[i].dep;
          const arrNext = stops[i + 1].arr;
          if (dep == null || arrNext == null) continue;
          if (minutes < dep - 1e-9) {
            if (i > 0 && stops[i].arr != null && minutes >= stops[i].arr - 1e-9) {
              found = this._atStation(trip, stops, i, lineIds);
            }
            break;
          }
          if (minutes <= arrNext + 1e-9) {
            found = this._onSegment(trip, stops, i, lineIds, minutes);
            break;
          }
        }
        if (found) out.push(found);
      }
      return out;
    }
  }

  return { TrainPositions, formatMinutes };
});
