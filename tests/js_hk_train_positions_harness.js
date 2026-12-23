/* Current-data Node harness for Hong Kong through-train positions. */
const fs = require('fs');
const path = require('path');
const TrainPositions = require('../web/train_positions.js');
const TimetableCodec = require('../web/timetable.js');

const root = path.resolve(__dirname, '..');
const network = JSON.parse(fs.readFileSync(path.join(root, 'data', 'processed', 'network.json'), 'utf8'));
const compact = JSON.parse(fs.readFileSync(path.join(root, 'web', 'timetable.json'), 'utf8'));
const trips = TimetableCodec.decodeTimetable(compact, network);
const manager = new TrainPositions.TrainPositions(network, trips);
const times = JSON.parse(fs.readFileSync(0, 'utf8'));
const results = times.map((minutes) =>
  manager.positionsAt(minutes).map((p) => ({
    tripCode: p.tripCode,
    lineName: p.lineName,
    line_id: p.line_id,
    status: p.status,
    from: p.from.name,
    to: p.to.name,
  }))
);
process.stdout.write(JSON.stringify(results));
