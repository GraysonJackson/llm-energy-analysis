// Capture four small pages of on-device watt readings in RAM for an idle pilot.
let rows = [];
let started = Shelly.getUptimeMs();
let timer = null;
let pageSize = 31;
let capacity = 124;

function sample() {
  let stamp = Shelly.getUptimeMs();
  let status = Shelly.getComponentStatus("switch", 0);
  let watts = null;
  if (status && typeof status.apower === "number" && status.apower >= 0) watts = status.apower;
  rows.push([stamp, watts]);
  if (rows.length === capacity) Timer.clear(timer);
}

function reply(req, res, data) {
  if (req.method !== "GET") {
    res.code = 405;
    res.send();
    return;
  }
  res.code = 200;
  res.headers = [["Content-Type", "application/json"]];
  res.body = JSON.stringify(data);
  res.send();
}

function page(req, res, first) {
  let items = [];
  for (let i = first; i < rows.length && i < first + pageSize; i++) items.push(rows[i]);
  reply(req, res, { started: started, first: first, rows: items });
}

HTTPServer.registerEndpoint("status", function (req, res) {
  reply(req, res, { started: started, now: Shelly.getUptimeMs(), count: rows.length, done: rows.length === capacity });
});
for (let i = 0; i < 4; i++) HTTPServer.registerEndpoint("samples" + i, page, i * pageSize);
sample();
timer = Timer.set(1000, true, sample);
