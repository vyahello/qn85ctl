/* QN85 Monitor — samples public Tizen SystemInfo values; optional LAN upload to qn85ctl.
 * Feature-detects every API. Never fabricates a value: unsupported → null + recorded error.
 * ES5 syntax for broad Tizen Web Runtime compatibility. */
(function () {
  "use strict";

  var HISTORY_MAX = 180;
  var QUEUE_MAX = 500;
  var history = [];
  var queue = [];
  var errors = {};
  var timer = null;
  var uploading = false;
  var settings = loadSettings();

  function $(id) { return document.getElementById(id); }
  function hasTizen() { return typeof tizen !== "undefined" && tizen && tizen.systeminfo; }
  function mib(b) { return b === null ? "—" : (b / 1048576).toFixed(0) + " MiB"; }

  function noteError(key, msg) {
    errors[key] = msg;
    var ul = $("errors"); ul.innerHTML = "";
    Object.keys(errors).forEach(function (k) {
      var li = document.createElement("li"); li.textContent = k + ": " + errors[k]; ul.appendChild(li);
    });
  }

  function validBytes(v) { return typeof v === "number" && isFinite(v) && v > 0 && v <= 68719476736; }

  function readMemory() {
    var total = null, avail = null;
    if (!hasTizen()) { noteError("tizen", "tizen.systeminfo not present (not running on a Tizen device)"); return [null, null]; }
    try {
      if (typeof tizen.systeminfo.getTotalMemory === "function") {
        var t = tizen.systeminfo.getTotalMemory();
        if (validBytes(t)) total = Math.round(t); else noteError("getTotalMemory", "invalid value " + t);
      } else noteError("getTotalMemory", "not supported");
    } catch (e) { noteError("getTotalMemory", e.name + ": " + e.message); }
    try {
      if (typeof tizen.systeminfo.getAvailableMemory === "function") {
        var a = tizen.systeminfo.getAvailableMemory();
        if (validBytes(a)) avail = Math.round(a); else noteError("getAvailableMemory", "invalid value " + a);
      } else noteError("getAvailableMemory", "not supported");
    } catch (e2) { noteError("getAvailableMemory", e2.name + ": " + e2.message); }
    if (total !== null && avail !== null && avail > total) {
      noteError("memory", "available > total; discarding sample values"); total = null; avail = null;
    }
    return [total, avail];
  }

  function readCpu(cb) {
    if (!hasTizen() || typeof tizen.systeminfo.getPropertyValue !== "function") { cb(null); return; }
    var done = false;
    var guard = setTimeout(function () { if (!done) { done = true; noteError("CPU", "no callback within 3 s"); cb(null); } }, 3000);
    try {
      tizen.systeminfo.getPropertyValue("CPU", function (cpu) {
        if (done) return; done = true; clearTimeout(guard);
        if (cpu && typeof cpu.load === "number" && isFinite(cpu.load) && cpu.load >= 0 && cpu.load <= 1) cb(cpu.load);
        else { noteError("CPU.load", "property missing or out of range: " + (cpu && cpu.load)); cb(null); }
      }, function (err) {
        if (done) return; done = true; clearTimeout(guard);
        noteError("CPU", (err && err.name) + ": " + (err && err.message)); cb(null);
      });
    } catch (e) { done = true; clearTimeout(guard); noteError("CPU", e.name + ": " + e.message); cb(null); }
  }

  function sample() {
    var mem = readMemory();
    readCpu(function (load) {
      var s = { ts: Date.now(), total_memory: mem[0], available_memory: mem[1], cpu_load: load, errors: [] };
      Object.keys(errors).slice(0, 20).forEach(function (k) { s.errors.push((k + ": " + errors[k]).slice(0, 200)); });
      history.push(s); if (history.length > HISTORY_MAX) history.shift();
      render(s);
      if (settings.enabled) { queue.push(s); if (queue.length > QUEUE_MAX) queue.shift(); upload(); }
    });
  }

  function render(s) {
    $("total").textContent = mib(s.total_memory);
    $("avail").textContent = mib(s.available_memory);
    $("used").textContent = (s.total_memory !== null && s.available_memory !== null) ? mib(s.total_memory - s.available_memory) : "—";
    $("cpu").textContent = s.cpu_load === null ? "n/a" : (s.cpu_load * 100).toFixed(1) + " %";
    $("sampleTime").textContent = "last sample " + new Date(s.ts).toLocaleTimeString();
    var ok = s.total_memory !== null || s.available_memory !== null;
    var st = $("apiStatus");
    st.textContent = ok ? "SystemInfo API OK" : "SystemInfo unavailable";
    st.className = "pill " + (ok ? "ok" : "bad");
    drawChart();
  }

  function drawChart() {
    var c = $("chart"), g = c.getContext("2d"), w = c.width, h = c.height;
    g.clearRect(0, 0, w, h);
    g.strokeStyle = "#262b33"; g.lineWidth = 1;
    for (var y = 0; y <= 4; y++) { g.beginPath(); g.moveTo(0, y * h / 4); g.lineTo(w, y * h / 4); g.stroke(); }
    function line(key, color, max) {
      g.strokeStyle = color; g.lineWidth = 3; g.beginPath(); var started = false;
      history.forEach(function (s, i) {
        var v = s[key]; if (v === null || !max) { started = false; return; }
        var x = i * w / (HISTORY_MAX - 1), yy = h - (v / max) * h;
        if (!started) { g.moveTo(x, yy); started = true; } else g.lineTo(x, yy);
      });
      g.stroke();
    }
    var tot = null;
    history.forEach(function (s) { if (s.total_memory) tot = s.total_memory; });
    line("available_memory", "#60a5fa", tot);
    line("cpu_load", "#f59e0b", 1);
  }

  function upload() {
    if (uploading || !queue.length || !settings.host) return;
    uploading = true;
    var batch = queue.slice(0, 100);
    var xhr = new XMLHttpRequest();
    xhr.open("POST", "http://" + settings.host + ":" + settings.port + "/v1/samples", true);
    xhr.timeout = 4000;
    xhr.setRequestHeader("Content-Type", "application/json");
    xhr.setRequestHeader("X-QN85-Token", settings.token);
    xhr.onload = function () {
      uploading = false;
      var st = $("uploadStatus");
      if (xhr.status === 200) { queue.splice(0, batch.length); st.textContent = "uploaded " + batch.length; st.className = "pill ok"; }
      else if (xhr.status === 422 || xhr.status === 400) { queue.splice(0, batch.length); st.textContent = "rejected " + xhr.status; st.className = "pill bad"; }
      else { st.textContent = "HTTP " + xhr.status + " (queued " + queue.length + ")"; st.className = "pill warn"; }
    };
    xhr.onerror = xhr.ontimeout = function () {
      uploading = false; var st = $("uploadStatus");
      st.textContent = "receiver unreachable (queued " + queue.length + ")"; st.className = "pill warn";
    };
    xhr.send(JSON.stringify({ v: 1, samples: batch }));
  }

  function isPrivateIPv4(ip) {
    var m = /^(\d+)\.(\d+)\.(\d+)\.(\d+)$/.exec(ip); if (!m) return false;
    var a = +m[1], b = +m[2];
    return a === 10 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168);
  }

  function loadSettings() {
    try { var v = JSON.parse(localStorage.getItem("qn85mon") || ""); if (v && typeof v === "object") return v; } catch (e) { /* fall through */ }
    return { host: "", port: 8765, token: "", interval: 5, enabled: false };
  }

  function saveSettings() {
    var host = $("host").value.trim(), port = parseInt($("port").value, 10), interval = parseInt($("interval").value, 10);
    if (!isPrivateIPv4(host)) { noteError("settings", "host must be a private LAN IPv4"); return; }
    if (!(port > 0 && port < 65536)) { noteError("settings", "invalid port"); return; }
    if (!(interval >= 2 && interval <= 300)) interval = 5;
    settings = { host: host, port: port, token: $("token").value.trim(), interval: interval, enabled: true };
    localStorage.setItem("qn85mon", JSON.stringify(settings));
    delete errors.settings; restart();
  }

  function restart() {
    if (timer) clearInterval(timer);
    timer = setInterval(sample, (settings.interval || 5) * 1000);
    $("uploadStatus").textContent = settings.enabled ? "upload on" : "upload off";
    sample();
  }

  function init() {
    $("host").value = settings.host || ""; $("port").value = settings.port || 8765;
    $("token").value = settings.token || ""; $("interval").value = settings.interval || 5;
    $("save").addEventListener("click", saveSettings);
    $("stop").addEventListener("click", function () {
      settings.enabled = false; localStorage.setItem("qn85mon", JSON.stringify(settings)); restart();
    });
    document.addEventListener("keydown", function (e) {
      if (e.keyCode === 10009) {  // Back key
        try { tizen.application.getCurrentApplication().exit(); } catch (err) { /* not on TV */ }
      }
    });
    var focusables = Array.prototype.slice.call(document.querySelectorAll("input, button"));
    document.addEventListener("keydown", function (e) {
      var i = focusables.indexOf(document.activeElement);
      if (e.keyCode === 40 || (e.keyCode === 39 && document.activeElement.tagName === "BUTTON")) { focusables[Math.min(i + 1, focusables.length - 1)].focus(); e.preventDefault(); }
      if (e.keyCode === 38 || (e.keyCode === 37 && document.activeElement.tagName === "BUTTON")) { focusables[Math.max(i - 1, 0)].focus(); e.preventDefault(); }
    });
    focusables[0].focus();
    restart();
  }

  window.addEventListener("load", init);
})();
