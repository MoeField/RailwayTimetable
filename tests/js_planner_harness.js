/* Node harness used by tests/test_js_planner.py.  Reads a JSON array of
 * [origin, destination, departure_time, transfer_mode] cases from stdin and
 * writes the JavaScript planner results to stdout.
 */
const fs = require('fs');
const path = require('path');
const Planner = require('../web/planner.js');
const TimetableCodec = require('../web/timetable.js');

const root = path.resolve(__dirname, '..');
const network = JSON.parse(fs.readFileSync(path.join(root, 'data', 'processed', 'network.json'), 'utf8'));
const compact = JSON.parse(fs.readFileSync(path.join(root, 'web', 'timetable.json'), 'utf8'));
const trips = TimetableCodec.decodeTimetable(compact, network);
const transferCsv = fs.readFileSync(path.join(root, 'data', 'transfer_times.csv'), 'utf8');
const router = new Planner.JourneyRouter(network, trips, transferCsv);
const cases = JSON.parse(fs.readFileSync(0, 'utf8'));
const results = cases.map((caseRow) => {
  const [origin, destination, departure, mode, timeMode] = caseRow;
  try {
    return timeMode === 'arrive'
      ? router.planArriveBy(origin, destination, departure, mode)
      : router.plan(origin, destination, departure, mode);
  } catch (err) {
    return { error: err.message };
  }
});
process.stdout.write(JSON.stringify(results));
