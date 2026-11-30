// This script reads the meter once a second and keeps the most recent three minutes in RAM.
let capacity = 180;
let rows = [];
let next = 0;
let epoch = Shelly.getUptimeMs();
let timer = null;

function sample() {
  let stamp = Shelly.getUptimeMs();
  if (stamp - epoch >= 11400000) {
    Timer.clear(timer);
    return;
  }
  let status = Shelly.getComponentStatus("switch", 0);
  let watts = null;
  if (status && typeof status.apower === "number" && status.apower >= 0) watts = status.apower;
  rows[next % capacity] = [stamp, watts];
  next++;
}

HTTPServer.registerEndpoint("samples", function (req, res) {
  if (req.method !== "GET") {
    res.code = 405;
    res.send();
    return;
  }
  let first = next - 3;
  let q = req.query;
  if (typeof q === "string" && q.length > 0) {
    first = 0;
    if (q.length > 8) {
      res.code = 400;
      res.send();
      return;
    }
    for (let i = 0; i < q.length; i++) {
      let digit = "0123456789".indexOf(q.slice(i, i + 1));
      if (digit < 0) {
        res.code = 400;
        res.send();
        return;
      }
      first = first * 10 + digit;
    }
  }
  if (first < 0) first = 0;
  if (first < next - capacity) first = next - capacity;
  if (first > next) first = next;
  let page = [];
  for (let i = first; i < next && i < first + 30; i++) page.push(rows[i % capacity]);
  res.headers = [["Content-Type", "application/json"]];
  res.body = JSON.stringify({ epoch: epoch, now: Shelly.getUptimeMs(), first: first, next: next, rows: page });
  res.send();
});

sample();
timer = Timer.set(1000, true, sample);
