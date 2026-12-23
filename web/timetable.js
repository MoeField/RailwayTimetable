/* Decoder for the compact browser timetable.
 *
 * The full data/processed/intercity_trips.json is the build source and the
 * Python reference input.  The browser fetches a smaller representation:
 * station ids plus per-trip stop rows encoded as
 *   [stationIndex, arrivalDelta, departureDelta]
 * (and an optional fourth item with the builder's line_ids).
 * where each delta is relative to the previous stop.  This cuts the timetable
 * payload substantially while leaving the planner and train-position code
 * unchanged after decoding.
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.TimetableCodec = factory();
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  function decodeTimetable(compact, network) {
    if (!compact || compact.version !== 1 || !Array.isArray(compact.trips)) {
      throw new Error('unsupported compact timetable format');
    }
    const stationById = new Map(((network && network.stations) || []).map((s) => [s.id, s]));
    const stationIds = compact.station_ids || [];
    return compact.trips.map((row) => {
      const [code, classCode, stopRows, lineIds] = row;
      let previousArrival = 0;
      let previousDeparture = 0;
      const stops = (stopRows || []).map((stopRow, index) => {
        const [stationIndex, arrivalDelta, departureDelta] = stopRow;
        previousArrival += arrivalDelta;
        previousDeparture += departureDelta;
        const stationId = stationIds[stationIndex];
        const station = stationById.get(stationId);
        return {
          seq: index + 1,
          station_id: stationId,
          station_name: station ? station.name : stationId,
          arr: previousArrival,
          dep: previousDeparture,
        };
      });
      return {
        train_code: code,
        line_ids: Array.isArray(lineIds) ? lineIds : [],
        service_class: classCode === 'b' ? 'bus_intercity' : 'ticket_12306',
        stops,
      };
    });
  }

  return { decodeTimetable };
});
