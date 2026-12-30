/* Frameforge cartoon kit (D-113). Frameforge puts it into every generated page; the model only calls it.
   Every pose is a pure function of the timeline's time, so any frame can be rendered in any order. */
window.FF = (function () {
  "use strict";
  var NS = "http://www.w3.org/2000/svg", PI = Math.PI, RAD = PI / 180;
  function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }
  function lerp(a, b, u) { return a + (b - a) * u; }
  function smooth(u) { u = clamp(u, 0, 1); return u * u * (3 - 2 * u); }
  function wave(t, period, phase) { return Math.sin(2 * PI * (t / period + (phase || 0))); }
  function r2(v) { return Math.round(v * 100) / 100; }
  function rnd(n) { var s = Math.sin(n * 127.1 + 311.7) * 43758.5453; return s - Math.floor(s); }
  function seedOf(text) { var h = 7; for (var i = 0; i < text.length; i++) h = (h * 31 + text.charCodeAt(i)) % 9973; return h; }
  function pair(text, a, b) { var p = String(text || "").trim().split(/[\s,]+/).map(Number); return p.length > 1 && !p.some(isNaN) ? p : [a, b]; }
  function list(nodes) { return Array.prototype.slice.call(nodes); }
  function make(tag, attrs, parent) {
    var e = document.createElementNS(NS, tag);
    for (var k in attrs) e.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(e);
    return e;
  }
  function one(target) {
    var e = typeof target === "string" ? document.querySelector(target) : target;
    if (!e) throw new Error("FF: nothing matches " + target);
    return e;
  }
  /* 0 to 1, a little past it, and back. */
  function over(u, c) { return 1 + (c + 1) * Math.pow(u - 1, 3) + c * Math.pow(u - 1, 2); }
  var EASE = {
    linear: function (u) { return u; },
    inOut: smooth,
    out: function (u) { return 1 - Math.pow(1 - u, 3); },
    in: function (u) { return u * u * u; },
    /* A small move the other way first, then past the pose, then settle: cartoon acting. */
    act: function (u) { return u < 0.22 ? -0.1 * Math.sin(PI * u / 0.22) : over((u - 0.22) / 0.78, 1.2); },
    pop: function (u) { return over(u, 1.9); },
    bounce: function (u) { return 1 - Math.exp(-6 * u) * Math.cos(13 * u) * (1 - u); }
  };

  /* ---- one clock for everything ---- */
  var clocks = [];
  function each(tl, fn) {
    var c = clocks.filter(function (k) { return k.tl === tl; })[0];
    if (!c) {
      var root = document.querySelector("[data-composition-id]"), now = 0;
      var total = Number(root && root.getAttribute("data-duration")) || 60;
      c = { tl: tl, fns: [], draw: function (t) { for (var i = 0; i < c.fns.length; i++) c.fns[i](t); } };
      /* A property with a setter: GSAP writes it on every seek, also when callbacks are off. */
      var proxy = { get t() { return now; }, set t(v) { now = v; c.draw(v); } };
      tl.fromTo(proxy, { t: 0 }, { t: total, duration: total, ease: "none" }, 0);
      clocks.push(c);
      Promise.resolve().then(function () { c.draw(now); });
    }
    c.fns.push(fn);
  }

  /* ---- a value that is keyed over time ---- */
  function Track(start) { this.start = start; this.keys = []; }
  Track.prototype.key = function (t, dur, to, ease) {
    var k = { t: t, d: Math.max(0.001, dur), to: to, e: typeof ease === "function" ? ease : EASE[ease] || smooth, n: this.keys.length };
    this.keys.push(k);
    this.keys.sort(function (a, b) { return a.t - b.t || a.n - b.n; });
    for (var i = 0; i < this.keys.length; i++) this.keys[i].from = this.at(this.keys[i].t, i);
    return k;
  };
  Track.prototype.at = function (t, upTo) {
    for (var i = (upTo === undefined ? this.keys.length : upTo) - 1; i >= 0; i--) {
      var k = this.keys[i];
      if (t >= k.t) return t >= k.t + k.d ? k.to : k.from + (k.to - k.from) * k.e((t - k.t) / k.d);
    }
    return this.start;
  };

  /* ---- acting vocabulary ----
     Arms: a = the upper arm away from the body in degrees (0 hangs, 90 level, 170 up), e = the elbow's
     bend (positive folds the forearm up and outwards, negative across the body). */
  var POSES = {
    stand: { aL: 9, eL: 12, aR: 9, eR: 12, lean: 0, head: 0, hip: 0 },
    relaxed: { aL: 14, eL: 22, aR: 6, eR: 30, lean: -2, head: 3, hip: 2 },
    hips: { aL: 52, eL: -105, aR: 52, eR: -105, lean: 0, head: 2, hip: 0 },
    wave: { aL: 12, eL: 16, aR: 112, eR: 48, lean: -4, head: 6, hip: 0 },
    point: { aL: 16, eL: 24, aR: 88, eR: 2, lean: 5, head: 3, hip: 3 },
    pointUp: { aL: 14, eL: 26, aR: 138, eR: 8, lean: -5, head: -5, hip: 0 },
    cheer: { aL: 136, eL: 18, aR: 136, eR: 18, lean: 0, head: -4, hip: -2 },
    think: { aL: 34, eL: -112, aR: 30, eR: -168, lean: -4, head: 8, hip: 2 },
    shrug: { aL: 44, eL: 74, aR: 44, eR: 74, lean: 0, head: 9, hip: 3 },
    present: { aL: 20, eL: 30, aR: 66, eR: 34, lean: -3, head: 4, hip: 0 },
    explain: { aL: 40, eL: 62, aR: 46, eR: 56, lean: 3, head: 3, hip: 2 },
    hold: { aL: 28, eL: -72, aR: 28, eR: -72, lean: 2, head: 6, hip: 3 },
    show: { aL: 14, eL: 22, aR: 62, eR: 72, lean: -3, head: 4, hip: 0 },
    crouch: { aL: 34, eL: 34, aR: 40, eR: 26, lean: 20, head: -10, hip: 34 },
    peek: { aL: 26, eL: 40, aR: 40, eR: 60, lean: 17, head: 6, hip: 12 },
    scared: { aL: 40, eL: -150, aR: 40, eR: -150, lean: -11, head: -4, hip: 16 },
    recoil: { aL: 74, eL: 52, aR: 80, eR: 46, lean: -17, head: -9, hip: 8 },
    sad: { aL: 3, eL: 4, aR: 3, eR: 4, lean: 7, head: 12, hip: 6 },
    proud: { aL: 50, eL: -98, aR: 50, eR: -98, lean: -8, head: -7, hip: -2 },
    hug: { aL: 66, eL: -62, aR: 66, eR: -62, lean: 5, head: 8, hip: 2 },
    lookOut: { aL: 16, eL: 20, aR: 118, eR: 80, lean: 7, head: -3, hip: 2 }
  };
  /* bY/bR brows down and inner tilt, lid eye opening, s smile, o mouth open, w mouth width */
  var FEELINGS = {
    calm: { bY: 0, bR: 0, lid: 1, s: 0.35, o: 0, w: 1 },
    happy: { bY: -4, bR: 0, lid: 0.94, s: 0.9, o: 0.16, w: 1.15 },
    excited: { bY: -10, bR: 0, lid: 1.14, s: 1, o: 0.72, w: 1.25 },
    laugh: { bY: -7, bR: 0, lid: 0.3, s: 1, o: 0.85, w: 1.25 },
    surprised: { bY: -14, bR: 4, lid: 1.24, s: -0.05, o: 0.85, w: 0.62 },
    scared: { bY: -8, bR: 16, lid: 1.2, s: -0.6, o: 0.4, w: 1.05 },
    sad: { bY: 1, bR: 17, lid: 0.72, s: -0.8, o: 0, w: 0.85 },
    angry: { bY: 6, bR: -19, lid: 0.76, s: -0.65, o: 0.1, w: 0.95 },
    curious: { bY: -7, bR: 3, lid: 1.08, s: 0.2, o: 0.14, w: 0.72 },
    determined: { bY: 4, bR: -12, lid: 0.86, s: 0.3, o: 0, w: 0.95 },
    worried: { bY: -3, bR: 14, lid: 1, s: -0.4, o: 0.08, w: 0.8 },
    sleepy: { bY: 3, bR: 4, lid: 0.36, s: 0.1, o: 0.05, w: 0.7 }
  };
  /* How late each part starts, so that a move flows from the body out to the hands. */
  var DELAY = { head: 0.05, aL: 0.05, aR: 0.03, eL: 0.11, eR: 0.09 };
  var START = { x: 0, y: 0, hip: 0, lean: 0, head: 0, aL: 9, eL: 12, aR: 9, eR: 12, turn: 0, lookX: 0, lookY: 0, bY: 0, bR: 0, lid: 1, s: 0.35, o: 0, w: 1 };

  /* The middle joint of a two-part limb, bent towards `side` (1 right, -1 left for a hanging limb). */
  function joint(S, W, l1, l2, side) {
    var dx = W[0] - S[0], dy = W[1] - S[1], full = Math.max(0.001, Math.hypot(dx, dy)), d = clamp(full, 1, l1 + l2 - 0.5);
    var k = (l1 * l1 - l2 * l2 + d * d) / (2 * d), h = Math.sqrt(Math.max(0, l1 * l1 - k * k)), ux = dx / full, uy = dy / full;
    return [S[0] + ux * k + uy * h * side, S[1] + uy * k - ux * h * side];
  }

  function Actor(tl, target, o) {
    o = o || {};
    var self = this, host = one(target);
    this.seed = seedOf(host.id || "actor") + (o.seed || 0);
    var ch = this.ch = host.classList.contains("ff-char") ? host : host.querySelector(".ff-char");
    if (!ch) throw new Error("FF.actor: " + target + " has no .ff-char inside");
    if (host === ch) throw new Error("FF.actor: put the .ff-char of " + target + " inside a placement <g id transform>");
    var m = host.transform.baseVal.consolidate();
    this.scale = m ? Math.hypot(m.matrix.a, m.matrix.b) || 1 : 1;
    this.flip = m && m.matrix.a < 0 ? -1 : 1;
    this.home = m ? [m.matrix.e, m.matrix.f] : [0, 0];
    this.kind = ch.getAttribute("data-rig") || "biped";
    /* Animals are drawn from the side, facing right, and turn round as a whole. */
    this.sideView = this.kind !== "biped";
    this.tracks = {};
    for (var k in START) this.tracks[k] = new Track(START[k]);
    this.moves = []; this.layers = []; this.energy = o.energy === undefined ? 1 : o.energy;
    var q = function (c) { return ch.querySelector(".ff-" + c); };
    this.el = { body: q("body"), head: q("head"), face: q("face"), brows: q("brows"), eyes: q("eyes"), pupils: q("pupils"), shadow: q("shadow"), tail: q("tail"), wingL: q("wing-l"), wingR: q("wing-r") };
    this.lags = list(ch.querySelectorAll(".ff-lag"));
    this.limbs = {};
    ["arm-l", "arm-r", "leg-l", "leg-r", "leg-bl", "leg-br"].forEach(function (name) {
      var g = q(name);
      if (!g) return;
      var len = pair(g.getAttribute("data-len"), 40, 38), w = Number(g.getAttribute("data-w")) || 20;
      function tube(color, width, more) { return make("path", Object.assign({ fill: "none", "stroke-linecap": "round", "stroke-linejoin": "round", stroke: color, "stroke-width": width }, more), g); }
      var low = g.getAttribute("data-color2");
      self.limbs[name] = {
        from: pair(g.getAttribute("data-from"), 0, 0), l1: len[0], l2: len[1], side: /l$/.test(name) ? -1 : 1,
        out: tube(g.getAttribute("data-line") || "#2B1B2E", w + 10), low: low ? tube(low, w) : null, main: tube(g.getAttribute("data-color") || "#1FA39B", w),
        shine: tube("#FFFFFF", w * 0.2, { opacity: 0.22, transform: "translate(" + r2(w * 0.2) + ",-1)" }),
        end: q(name.replace("arm", "hand").replace("leg", "foot"))
      };
    });
    var leg = this.limbs["leg-l"] || this.limbs["leg-r"];
    this.legs = leg ? (leg.l1 + leg.l2) / 88 : 1;
    var mo = q("mouth");
    if (mo) {
      while (mo.firstChild) mo.removeChild(mo.firstChild);
      this.m = {
        at: pair(mo.getAttribute("data-at"), 0, -203), w: Number(mo.getAttribute("data-w")) || 17,
        hole: make("path", { fill: "#6E1A28", stroke: "#2B1B2E", "stroke-width": 4.5, "stroke-linejoin": "round", "stroke-linecap": "round" }, mo),
        tongue: make("path", { fill: "#FF7E86" }, mo), teeth: make("path", { fill: "#FFFFFF" }, mo)
      };
    }
    each(tl, function (t) { self.draw(t); });
  }
  var A = Actor.prototype;
  A.set = function (t, dur, values, ease) {
    for (var k in values) {
      if (!this.tracks[k]) throw new Error("FF: unknown channel " + k);
      this.tracks[k].key(t + (dur > 0.12 ? DELAY[k] || 0 : 0), dur, values[k], ease);
    }
    return this;
  };
  A.pose = function (name, t, o) {
    o = o || {};
    if (!POSES[name]) throw new Error("FF: no pose " + name + "; use " + Object.keys(POSES).join(", "));
    var p = Object.assign({}, POSES[name], o.set || {});
    if (o.mirror) p = Object.assign({}, p, { aL: p.aR, eL: p.eR, aR: p.aL, eR: p.eL });
    if (o.mirror || (!(o.set && "lean" in o.set) && this.tracks.turn.at(t + 0.01) < -0.2)) p.lean = -p.lean;
    return this.set(t, o.dur || 0.5, p, o.ease || "act");
  };
  A.feel = function (name, t, dur) {
    if (!FEELINGS[name]) throw new Error("FF: no feeling " + name + "; use " + Object.keys(FEELINGS).join(", "));
    return this.set(t, dur || 0.28, FEELINGS[name], "pop");
  };
  /* Look at a scene point [x, y], another actor, or "left" | "right" | "up" | "down" | "front". */
  A.look = function (where, t, o) {
    var v = { left: [-1, 0], right: [1, 0], up: [0.2, -1], down: [0.2, 1], front: [0, 0] }[where];
    if (!v) {
      var p = where instanceof Actor ? where.headAt(t) : where, h = this.headAt(t), dx = p[0] - h[0], dy = p[1] - h[1], d = Math.max(160, Math.hypot(dx, dy));
      v = [dx / d, dy / d];
    }
    var x = v[0] * this.flip;
    this.set(t, 0.16, { lookX: x, lookY: v[1] }, "out"); /* the eyes go first, then the head */
    return this.set(t + 0.07, (o && o.dur) || 0.38, { turn: x, head: v[1] * 7 + x * 3 }, "act");
  };
  A.sceneX = function (t) { return this.home[0] + this.tracks.x.at(t) * this.scale * this.flip; };
  A.sceneY = function (t) { return this.home[1] + this.tracks.y.at(t) * this.scale; };
  A.headAt = function (t) { return [this.sceneX(t), this.sceneY(t) - 240 * this.scale]; };
  /* Travel to scene x (and y). The steps come from the distance, so planted feet never slide. */
  function travel(u) { var r = 0.12, k = 1 - r; return u < r ? u * u / (2 * r * k) : u > k ? 1 - (1 - u) * (1 - u) / (2 * r * k) : (u - r / 2) / k; }
  A.go = function (x, t0, t1, o) {
    o = o || {};
    var from = this.tracks.x.at(t0), to = (x - this.home[0]) / this.scale * this.flip, dist = Math.abs(to - from), dur = Math.max(0.2, t1 - t0), dir = to >= from ? 1 : -1;
    var run = o.style === "run", sneak = o.style === "sneak", cycles = Math.max(0.5, Math.round(dist / ((sneak ? 88 : run ? 235 : 132) * this.legs) * 2) / 2);
    this.tracks.x.key(t0, dur, to, travel);
    if (o.y !== undefined) this.tracks.y.key(t0, dur, (o.y - this.home[1]) / this.scale, travel);
    this.set(t0 - 0.02, 0.25, { turn: dir * 0.85, lookX: dir * 0.7, lookY: 0 }, "out");
    this.set(t0 + 0.2, 0.2, POSES.stand, "inOut"); /* the old pose is over when the walk ends */
    this.moves.push({ t0: t0, t1: t0 + dur, from: from, dir: dir, run: run, sneak: sneak, step: Math.max(1, dist / cycles) });
    return this;
  };
  A.walk = function (x, t0, t1, o) { return this.go(x, t0, t1, Object.assign({ style: "walk" }, o)); };
  A.run = function (x, t0, t1, o) { return this.go(x, t0, t1, Object.assign({ style: "run" }, o)); };
  A.sneak = function (x, t0, t1, o) { return this.go(x, t0, t1, Object.assign({ style: "sneak" }, o)); };
  function ups(p, u) { p.aL = lerp(p.aL, 122, u); p.aR = lerp(p.aR, 128, u); p.eL = lerp(p.eL, 16, u); p.eR = lerp(p.eR, 12, u); }
  /* Crouch, stretch, air, squash, settle. `to` is the scene x of the landing. */
  A.jump = function (t, o) {
    o = o || {};
    var h = (o.height || 120) / this.scale, air = o.air || clamp(0.3 + h / 420, 0.36, 0.8), land = 0.22 + air;
    if (o.to !== undefined) this.tracks.x.key(t + 0.22, air, (o.to - this.home[0]) / this.scale * this.flip, "linear");
    this.layers.push({ t0: t, t1: t + land + 0.6, fn: function (p, now) {
      var a = now - t, c;
      if (a < 0.22) {
        c = smooth(a / 0.17); p.hip += 30 * c; p.sq -= 0.1 * c; p.aL -= 30 * c; p.aR -= 30 * c;
      } else if (a < land) {
        c = (a - 0.22) / air; var up = Math.sin(PI * c);
        p.up += h * 4 * c * (1 - c); p.sq += 0.13 * Math.cos(PI * c) * (c < 0.5 ? 1 : -0.7); p.tuck = up;
        ups(p, up);
      } else {
        c = Math.exp(-7 * (a - land)) * Math.cos(15 * (a - land)); p.hip += 32 * c; p.sq -= 0.16 * c; p.aL += 26 * c; p.aR += 26 * c; p.head += 6 * c;
      }
    } });
    return this;
  };
  function between(self, t0, t1, fade, fn) {
    self.layers.push({ t0: t0, t1: t1, fn: function (p, t) { fn(p, smooth((t - t0) / fade) * smooth((t1 - t) / fade), t - t0); } });
    return self;
  }
  /* Speak: syllables of uneven length, with nods and hand beats. */
  A.talk = function (t0, t1) {
    var s = this.seed;
    return between(this, t0, t1, 0.12, function (p, w, a) {
      var n = Math.floor(a * 6.5), f = a * 6.5 - n, big = rnd(s + n * 3 + 1) < 0.16 ? 0 : 0.25 + 0.6 * rnd(s + n);
      p.o += w * big * Math.sin(PI * f); p.w += w * 0.28 * (rnd(s + n * 7) - 0.5);
      p.head += w * (3.2 * wave(a, 0.93) + 2 * wave(a, 0.41, 0.3)); p.bY -= w * 4 * Math.max(0, wave(a, 1.3));
      p.eR += w * 13 * wave(a, 0.86); p.aR += w * 6 * wave(a, 0.86, 0.12); p.eL += w * 9 * wave(a, 1.07, 0.4);
    });
  };
  A.waveHand = function (t0, t1) {
    this.pose("wave", t0);
    return between(this, t0 + 0.3, t1, 0.15, function (p, w, a) { p.eR += w * 34 * wave(a, 0.42); p.handR += w * 20 * wave(a, 0.42, -0.12); p.head += w * 3 * wave(a, 0.84); });
  };
  A.shiver = function (t0, t1) { return between(this, t0, t1, 0.15, function (p, w, a) { p.dx += w * 2.6 * wave(a, 0.1); p.head += w * 1.6 * wave(a, 0.14); }); };
  A.laugh = function (t0, t1) {
    this.feel("laugh", t0);
    return between(this, t0, t1, 0.15, function (p, w, a) { var k = Math.abs(wave(a, 0.36)); p.hip += w * 7 * k; p.sq += w * 0.03 * (k - 0.5); p.head -= w * (5 + 3 * k); p.o += w * 0.2 * (k - 0.5); });
  };
  A.nod = function (t, times) { return between(this, t, t + 0.36 * (times || 2), 0.08, function (p, w, a) { p.head += w * 9 * Math.max(0, wave(a, 0.36)); p.lookY += w * 0.2; }); };
  A.shakeHead = function (t, times) { return between(this, t, t + 0.4 * (times || 2), 0.08, function (p, w, a) { p.turn += w * 0.8 * wave(a, 0.4); }); };
  A.dance = function (t0, t1) {
    return between(this, t0, t1, 0.25, function (p, w, a) {
      var k = wave(a, 0.96);
      p.hip += w * 13 * Math.abs(k); p.lean += w * 9 * k; p.head -= w * 8 * wave(a, 0.96, -0.08); p.aL += w * (55 + 35 * k); p.aR += w * (55 - 35 * k); p.eL += w * 45; p.eR += w * 45;
    });
  };
  /* Fly along a smooth curve through scene points, banking and beating the wings. */
  A.fly = function (points, t0, t1) {
    var self = this, d = Math.max(0.2, t1 - t0), P = [[this.tracks.x.at(t0), this.tracks.y.at(t0)]], n = points.length;
    points.forEach(function (p) { P.push([(p[0] - self.home[0]) / self.scale * self.flip, (p[1] - self.home[1]) / self.scale]); });
    function spot(u, k) {
      var s = clamp(u, 0, 1) * n, i = Math.min(n - 1, Math.floor(s)), f = s - i, a = P[Math.max(0, i - 1)][k], b = P[i][k], c = P[i + 1][k], e = P[Math.min(n, i + 2)][k];
      return 0.5 * (2 * b + (c - a) * f + (2 * a - 5 * b + 4 * c - e) * f * f + (3 * b - a - 3 * c + e) * f * f * f);
    }
    ["x", "y"].forEach(function (name, k) {
      var from = P[0][k], span = (P[n][k] - from) || 0.001;
      self.tracks[name].key(t0, d, from + span, function (u) { return (spot(smooth(u), k) - from) / span; });
    });
    return between(this, t0, t1, 0.2, function (p, w, a) {
      var u = smooth(a / d), v = smooth((a + 0.05) / d), dir = spot(v, 0) >= spot(u, 0) ? 1 : -1;
      p.tilt += w * dir * clamp((spot(v, 1) - spot(u, 1)) * 1.6, -24, 24); p.turn = lerp(p.turn, dir, w); p.flap = Math.max(p.flap, w);
    });
  };

  A.poseAt = function (t) {
    var p = {}, k, i, s = this.seed, e = this.energy;
    for (k in this.tracks) p[k] = this.tracks[k].at(t);
    p.up = p.sq = p.dx = p.tilt = p.handL = p.handR = p.tuck = p.flap = 0;
    /* Never frozen: breath, weight shift, drifting head and hands, darting eyes. */
    var b = p.breath = wave(t, 2.7, rnd(s));
    p.hip += e * (1.6 + 1.6 * b); p.lean += e * 1.3 * wave(t, 5.3, rnd(s + 1)); p.head += e * (1.8 * wave(t, 3.9, rnd(s + 2)) + 0.8 * wave(t, 2.1, rnd(s + 3)));
    p.aL += e * (2.4 * wave(t, 3.1, rnd(s + 4)) + 1.2 * b); p.aR += e * (2.4 * wave(t, 3.4, rnd(s + 5)) + 1.2 * b); p.eL += e * 4 * wave(t, 2.9, rnd(s + 6)); p.eR += e * 4 * wave(t, 3.3, rnd(s + 7));
    p.dx += e * 2 * wave(t, 6.1, rnd(s + 8));
    var beat = Math.floor(t / 1.15);
    p.lookX += e * 0.26 * (rnd(s + beat * 5) - 0.5); p.lookY += e * 0.2 * (rnd(s + beat * 9) - 0.5);
    /* Blinks at uneven times, sometimes twice. */
    var slot = Math.floor(t / 2.6), at = slot * 2.6 + 0.3 + 1.7 * rnd(s + slot * 3), blink = Math.max(0, 1 - Math.abs(t - at) / 0.075);
    if (rnd(s + slot) > 0.7) blink = Math.max(blink, 1 - Math.abs(t - at - 0.24) / 0.075);
    p.lid *= 1 - 0.94 * blink;
    for (i = 0; i < this.moves.length; i++) {
      var m = this.moves[i];
      if (t < m.t0 || t > m.t1) continue;
      var w = smooth((t - m.t0) / 0.16) * smooth((m.t1 - t) / 0.18), ph = Math.abs(this.tracks.x.at(t) - m.from) / m.step, two = Math.cos(4 * PI * ph);
      p.gait = { ph: ph, w: w, m: m };
      p.hip = lerp(p.hip, (m.run ? 12 + 7 * two : m.sneak ? 26 + 4 * two : 5 + 5 * two) * this.legs, w);
      if (m.run) p.up += w * 13 * Math.max(0, -two);
      p.lean = lerp(p.lean, m.dir * (m.run ? 15 : m.sneak ? 17 : 4), w) + w * 1.6 * wave(ph, 1); p.head += w * (2.4 * two - (m.run ? 6 * m.dir : 0)); p.sq -= w * 0.025 * two;
      var reach = m.run ? 58 : m.sneak ? 14 : 31, fold = m.run ? 82 : m.sneak ? 70 : 22, c = Math.cos(2 * PI * (ph + 0.25));
      p.swing = { w: w, l: reach * c * m.dir, r: -reach * c * m.dir, fold: fold * m.dir };
    }
    for (i = 0; i < this.layers.length; i++) if (t >= this.layers[i].t0 && t <= this.layers[i].t1) this.layers[i].fn(p, t);
    return p;
  };
  /* A foot in the gait: planted while it carries the body, then lifted forward in an arc: [x, y, turn]. */
  function step(p, half, size) {
    if (!p.gait) return [0, 0, 0];
    var g = p.gait, m = g.m, u = (g.ph + (half ? 0.25 : 0.75)) % 1, duty = m.run ? 0.36 : 0.58, far = duty * m.step / 2, k = g.w * p.ahead, v;
    if (u < duty) { v = u / duty; return [k * lerp(far, -far, v), 0, k * (v < 0.2 ? -20 * (1 - v / 0.2) : v > 0.7 ? 30 * (v - 0.7) / 0.3 : 0)]; }
    v = (u - duty) / (1 - duty);
    return [k * lerp(-far, far, smooth(v)), -g.w * size * (m.run ? 46 : m.sneak ? 32 : 21) * Math.sin(PI * Math.pow(v, 0.8)), k * lerp(30, -20, v)];
  }
  /* Draw a limb as one soft tube through its joint; returns the direction its end points in. */
  function bend(l, S, E, W) {
    var c = [E[0] * 1.55 - (S[0] + W[0]) * 0.275, E[1] * 1.55 - (S[1] + W[1]) * 0.275];
    function xy(p) { return r2(p[0]) + "," + r2(p[1]); }
    function mix(p, q, u) { return [lerp(p[0], q[0], u), lerp(p[1], q[1], u)]; }
    var d = "M" + xy(S) + " Q" + xy(c) + " " + xy(W);
    l.out.setAttribute("d", d);
    if (l.low) l.low.setAttribute("d", d);
    var a = l.low ? mix(S, c, 0.52) : c, end = l.low ? mix(a, mix(c, W, 0.52), 0.52) : W, top = "M" + xy(S) + " Q" + xy(a) + " " + xy(end);
    l.main.setAttribute("d", top); l.shine.setAttribute("d", top);
    return Math.atan2(W[1] - c[1], W[0] - c[0]) / RAD - 90;
  }
  function turnAbout(e, deg, x, y) { e.setAttribute("transform", "rotate(" + r2(deg) + " " + x + " " + y + ")"); }
  A.draw = function (t) {
    var p = this.poseAt(t), past = this.poseAt(t - 0.1), old = this.poseAt(t - 0.2), el = this.el, name, l, k, j;
    var face = this.sideView && p.turn < -0.15 ? -1 : 1;
    p.ahead = p.gait ? p.gait.m.dir * face : 1; p.lean *= face;
    var sy = 1 + p.sq + 0.004 * p.breath, sx = 1 / Math.sqrt(sy), quad = this.kind === "quad", hover = this.kind === "bird" ? 5 * p.flap * wave(t, 0.5) : 0;
    this.ch.setAttribute("transform", "translate(" + r2(p.x) + "," + r2(p.y - p.up + hover) + ") rotate(" + r2(p.tilt) + " 0 -110) scale(" + (sx * face).toFixed(4) + "," + sy.toFixed(4) + ")");
    if (el.shadow) {
      k = clamp(1 - p.up / 260, 0.35, 1);
      el.shadow.setAttribute("transform", "translate(0," + r2(p.up / sy) + ") scale(" + k.toFixed(3) + ")"); el.shadow.setAttribute("opacity", (0.3 * k).toFixed(3));
    }
    if (el.body) { j = pair(el.body.getAttribute("data-joint"), 0, -92); el.body.setAttribute("transform", "translate(" + r2(p.dx) + "," + r2(p.hip) + ") rotate(" + r2(p.lean * (quad ? 0.25 : 1)) + " " + j[0] + " " + j[1] + ")"); }
    for (name in this.limbs) {
      l = this.limbs[name];
      if (name.indexOf("leg") === 0) {
        /* Legs reach from the moving hips to feet that stay where they stand. */
        var hind = name.length > 5, f = step(p, (l.side > 0) !== hind, this.legs), S = [l.from[0] + p.dx, l.from[1] + p.hip], W = [l.from[0] + f[0], -14 + f[1] - p.tuck * 22 * this.legs];
        var dx = W[0] - S[0], dy = W[1] - S[1], far = Math.hypot(dx, dy), max = l.l1 + l.l2 - 0.5;
        if (far > max) W = [S[0] + dx * max / far, S[1] + dy * max / far];
        var side = this.sideView ? (hind ? -1 : 1) : p.gait ? p.gait.m.dir : p.turn > 0.3 ? 1 : p.turn < -0.3 ? -1 : l.side;
        var knee = joint(S, W, l.l1, l.l2, side), straight = p.gait || this.sideView ? 0 : 0.65 * (1 - clamp(p.hip / 22, 0, 1));
        bend(l, S, [lerp(knee[0], (S[0] + W[0]) / 2, straight), lerp(knee[1], (S[1] + W[1]) / 2, straight)], W);
        if (l.end) l.end.setAttribute("transform", "translate(" + r2(W[0]) + "," + r2(W[1]) + ") rotate(" + r2(f[2] + p.tuck * 16 * side) + ") scale(" + (this.sideView ? 1 : side * l.side) + ",1)");
      } else {
        var L = l.side < 0, up = 90 - l.side * (L ? p.aL : p.aR), low = up - l.side * (L ? p.eL : p.eR), drag = L ? past.eL - p.eL : past.eR - p.eR;
        if (p.swing) { k = L ? p.swing.l : p.swing.r; up = lerp(up, 90 - k, p.swing.w); low = lerp(low, 90 - k - p.swing.fold, p.swing.w); }
        /* A raised arm stretches a little, so that the hand clears a big cartoon head. */
        var grow = 1 + 0.38 * smooth(((L ? p.aL : p.aR) - 92) / 40) * (p.swing ? 1 - p.swing.w : 1);
        var E = [l.from[0] + grow * l.l1 * Math.cos(up * RAD), l.from[1] + grow * l.l1 * Math.sin(up * RAD)], H = [E[0] + grow * l.l2 * Math.cos(low * RAD), E[1] + grow * l.l2 * Math.sin(low * RAD)];
        k = bend(l, l.from, E, H) - l.side * (clamp(drag * 0.5, -26, 26) + (L ? p.handL : p.handR));
        if (l.end) l.end.setAttribute("transform", "translate(" + r2(H[0]) + "," + r2(H[1]) + ") rotate(" + r2(k) + ")");
      }
    }
    if (el.head) { j = pair(el.head.getAttribute("data-joint"), 0, -182); turnAbout(el.head, p.head - p.lean * 0.45, j[0], j[1]); }
    if (el.face) el.face.setAttribute("transform", "translate(" + r2(this.sideView ? 0 : 13 * clamp(p.turn, -1.2, 1.2)) + "," + r2(4 * clamp(p.lookY, -1, 1)) + ")");
    if (el.brows) {
      el.brows.setAttribute("transform", "translate(0," + r2(p.bY) + ")");
      list(el.brows.children).slice(0, 2).forEach(function (b, i) { var at = pair(b.getAttribute("data-joint"), i ? 24 : -24, -258); turnAbout(b, (i ? 1 : -1) * p.bR, at[0], at[1]); });
    }
    if (el.eyes) { k = Number(el.eyes.getAttribute("data-y")) || -232; el.eyes.setAttribute("transform", "translate(0," + k + ") scale(1," + clamp(p.lid, 0.06, 1.35).toFixed(3) + ") translate(0," + -k + ")"); }
    if (el.pupils) el.pupils.setAttribute("transform", "translate(" + r2(5 * face * clamp(p.lookX, -1.1, 1.1)) + "," + r2(6 * clamp(p.lookY, -1, 1)) + ")");
    if (this.m) this.drawMouth(p);
    /* Hair, scarves, skirts and ears drag behind a move and swing back. */
    function place(q) { return q.x + q.dx + q.lean * 1.6 + q.head; }
    var v1 = (place(p) - place(past)) * face, v2 = (place(past) - place(old)) * face, vy = p.up - p.hip - past.up + past.hip, seed = this.seed;
    this.lags.forEach(function (g, i) {
      var at = pair(g.getAttribute("data-joint"), 0, 0), hang = at[0] < -4 ? 1 : at[0] > 4 ? -1 : 0, amount = Number(g.getAttribute("data-amount")) || 1;
      turnAbout(g, clamp(amount * (0.85 * v1 + 0.45 * v2 + 0.55 * hang * vy + 2.6 * wave(t, 2.3, 0.17 * i + rnd(seed))), -48, 48), at[0], at[1]);
    });
    if (el.tail) { j = pair(el.tail.getAttribute("data-joint"), 0, 0); turnAbout(el.tail, 11 * wave(t, p.gait ? 0.5 : 1.3) - clamp(v1 * 0.4, -22, 22), j[0], j[1]); }
    [el.wingL, el.wingR].forEach(function (g, i) {
      if (!g) return;
      var at = pair(g.getAttribute("data-joint"), 0, 0);
      turnAbout(g, (i ? -1 : 1) * (p.flap * (22 + 44 * wave(t, 0.2)) + (1 - p.flap) * 2.5 * p.breath), at[0], at[1]);
    });
  };
  A.drawMouth = function (p) {
    var m = this.m, w = m.w * clamp(p.w, 0.4, 1.4), open = clamp(p.o, 0, 1), up = p.s * 13 - open * 5, down = p.s * 13 + open * 42, x = m.at[0], y = m.at[1] - p.s * 4 - open * 5, shut = open <= 0.03;
    function P(dx, dy) { return r2(x + dx) + "," + r2(y + dy); }
    m.hole.setAttribute("d", "M" + P(-w, 0) + " Q" + P(0, up) + " " + P(w, 0) + (shut ? "" : " C" + P(w * 0.95, down * 0.72) + " " + P(-w * 0.95, down * 0.72) + " " + P(-w, 0) + " Z"));
    m.hole.setAttribute("fill-opacity", shut ? 0 : 1);
    m.teeth.setAttribute("d", open < 0.3 ? "" : "M" + P(-w * 0.66, up * 0.3 + 2) + " Q" + P(0, up + 1) + " " + P(w * 0.66, up * 0.3 + 2) + " Q" + P(0, up + 9) + " " + P(-w * 0.66, up * 0.3 + 2) + " Z");
    m.tongue.setAttribute("d", open < 0.3 ? "" : "M" + P(-w * 0.5, down * 0.42) + " Q" + P(0, down * 0.27) + " " + P(w * 0.5, down * 0.42) + " Q" + P(0, down * 0.62) + " " + P(-w * 0.5, down * 0.42) + " Z");
  };

  /* ---- camera: layers with data-depth move by different amounts; the view never leaves the world ---- */
  function camera(tl, target, shots, o) {
    o = o || {};
    var g = one(target), world = pair(g.getAttribute("data-world"), 1920, 1080), W = Math.max(1920, world[0]), H = Math.max(1080, world[1]), layers = list(g.querySelectorAll("[data-depth]"));
    if (!layers.length) throw new Error("FF.camera: " + target + " needs layers with data-depth");
    var first = shots[0], keys = { x: new Track(first.x === undefined ? W / 2 : first.x), y: new Track(first.y === undefined ? H / 2 : first.y), zoom: new Track(first.zoom || 1) };
    shots.slice(1).forEach(function (s) { for (var k in keys) if (s[k] !== undefined) keys[k].key(s.t, s.dur === undefined ? 1 : s.dur, s[k], s.ease); });
    each(tl, function (t) {
      var z = keys.zoom.at(t), x = keys.x.at(t), y = keys.y.at(t), from = o.followFrom || 0, to = o.followTo === undefined ? 1e9 : o.followTo;
      if (o.follow && t >= from) {
        var late = 0;
        for (var i = 0; i < 6; i++) late += o.follow.sceneX(Math.min(t, to) - i * 0.07) / 6;
        x = lerp(x, late, smooth((t - from) / 0.8 + (from ? 0 : 1)));
      }
      z = clamp(z, 1, 4) * (1.012 + 0.006 * wave(t, 9.1)); x += 7 * wave(t, 7.3) / z; y += 4 * wave(t, 5.9, 0.2) / z;
      (o.shake || []).forEach(function (h) { var a = t - h.t, k = (h.power || 16) * Math.exp(-7 * a); if (a >= 0 && a < 0.6) { x += k * wave(a, 0.083); y += 0.8 * k * wave(a, 0.067, 0.2); } });
      layers.forEach(function (l) {
        var d = Number(l.getAttribute("data-depth")), zz = Math.max(1, 1 + (z - 1) * d), cx = W / 2 + (x - W / 2) * d, cy = H / 2 + (y - H / 2) * d;
        if (d <= 1) { cx = clamp(cx, 960 / zz, W - 960 / zz); cy = clamp(cy, 540 / zz, H - 540 / zz); }
        l.setAttribute("transform", "translate(960,540) scale(" + zz.toFixed(4) + ") translate(" + r2(-cx) + "," + r2(-cy) + ")");
      });
    });
  }

  /* ---- effects: `layer` is a <g> of the scene, places are scene coordinates ---- */
  function burst(tl, layer, n, t0, life, build, frame) {
    var g = make("g", { visibility: "hidden" }, one(layer)), bits = [];
    for (var i = 0; i < n; i++) bits.push(build(g, i));
    each(tl, function (t) {
      var u = (t - t0) / life, on = u >= 0 && u <= 1;
      g.setAttribute("visibility", on ? "inherit" : "hidden");
      if (on) bits.forEach(function (b, k) { frame(b, k, u); });
    });
  }
  function put(e, values) { for (var k in values) e.setAttribute(k, typeof values[k] === "number" ? r2(values[k]) : values[k]); }
  function puff(tl, layer, x, y, t, o) {
    o = o || {}; var s = o.size || 1;
    burst(tl, layer, 7, t, 0.6, function (g) { return make("circle", { fill: o.color || "#FFF6E5" }, g); }, function (c, i, u) {
      var d = (i / 6 - 0.5) * 2, k = 1 - Math.pow(1 - u, 3);
      put(c, { cx: x + d * 95 * s * k, cy: y - (26 + 24 * rnd(i)) * s * k * (1 - Math.abs(d) * 0.6), r: (10 + 13 * rnd(i + 4)) * s * (0.6 + k) * (1 - u * 0.5), opacity: 0.9 * (1 - u) });
    });
  }
  function sparkle(tl, layer, x, y, t, o) {
    o = o || {}; var s = o.size || 1, n = o.count || 9;
    burst(tl, layer, n, t, o.dur || 1.1, function (g) { return make("path", { d: "M0,-14 L3.5,-3.5 L14,0 L3.5,3.5 L0,14 L-3.5,3.5 L-14,0 L-3.5,-3.5 Z", fill: o.color || "#FFE27A" }, g); }, function (c, i, u) {
      var a = 2 * PI * (i / n + 0.13 * rnd(i)), v = clamp(u * 1.5 - 0.5 * rnd(i + 2), 0, 1), k = (40 + 85 * rnd(i + 7)) * s * (1 - Math.pow(1 - v, 2));
      put(c, { transform: "translate(" + r2(x + k * Math.cos(a)) + "," + r2(y + k * Math.sin(a)) + ") rotate(" + r2(90 * v) + ") scale(" + (1.25 * s * Math.sin(PI * v)).toFixed(3) + ")" });
    });
  }
  function pops(tl, layer, x, y, t, o) {
    o = o || {}; var s = o.size || 1;
    burst(tl, layer, 8, t, 0.4, function (g) { return make("line", { stroke: o.color || "#FFFFFF", "stroke-width": 8, "stroke-linecap": "round" }, g); }, function (c, i, u) {
      var a = 2 * PI * i / 8 + 0.2, r = (45 + 75 * (1 - Math.pow(1 - u, 3))) * s, q = r + 34 * s * (1 - u);
      put(c, { x1: x + r * Math.cos(a), y1: y + r * Math.sin(a), x2: x + q * Math.cos(a), y2: y + q * Math.sin(a), opacity: u > 0.92 ? 0 : 1 });
    });
  }
  /* Drifting bits for a whole scene: "leaves" | "petals" | "snow" | "rain" | "dust" | "fireflies". */
  var WEATHER = { leaves: [18, 120, "#E9A23B"], petals: [18, 85, "#FFB7CE"], snow: [70, 95, "#FFFFFF"], rain: [90, 1500, "#CFE8FF"], dust: [34, 0, "#FFF3C9"], fireflies: [22, 0, "#FFF08A"] };
  function weather(tl, layer, kind, t0, t1, o) {
    o = o || {}; var kit = WEATHER[kind];
    if (!kit) throw new Error("FF.weather: no " + kind + "; use " + Object.keys(WEATHER).join(", "));
    var g = make("g", {}, one(layer)), W = o.width || 1920, col = o.color || kit[2], bits = [];
    for (var i = 0; i < (o.count || kit[0]); i++) bits.push(kind === "rain" ? make("line", { x1: 0, y1: 0, x2: -9, y2: 42, stroke: col, "stroke-width": 3, opacity: 0.55, "stroke-linecap": "round" }, g) : kind === "leaves" || kind === "petals" ? make("path", { d: "M0,-12 Q13,0 0,14 Q-13,0 0,-12 Z", fill: col }, g) : make("circle", { r: kind === "snow" ? 3 + 5 * rnd(i) : 2 + 3 * rnd(i), fill: col }, g));
    each(tl, function (t) {
      if (t < t0 - 0.1 || t > t1 + 0.1) return;
      bits.forEach(function (b, i) {
        var x = rnd(i + 11) * W, y = rnd(i + 57) * 1080, rot = 0;
        if (kit[1]) {
          y = (y + kit[1] * (0.7 + 0.6 * rnd(i + 3)) * t) % 1160 - 40;
          if (kind === "rain") x -= 0.21 * y; else { x += 46 * wave(t, 3 + 2 * rnd(i), rnd(i + 5)); rot = 130 * wave(t, 4, rnd(i)); }
        } else {
          x += 60 * wave(t, 9 + 6 * rnd(i), rnd(i + 1)); y += 40 * wave(t, 7 + 5 * rnd(i + 2), rnd(i + 9));
          put(b, { opacity: 0.25 + 0.7 * Math.max(0, wave(t, 2 + 2 * rnd(i + 4), rnd(i))) });
        }
        put(b, { transform: "translate(" + r2(x) + "," + r2(y) + ") rotate(" + r2(rot) + ")" });
      });
    });
  }
  /* Plants, flags, lamps, boats: a living setting. The joint is the fixed point in the element's own units. */
  function sway(tl, selector, o) {
    o = o || {}; var T = o.period || 2.6;
    list(document.querySelectorAll(selector)).forEach(function (e, i) {
      var j = o.joint || pair(e.getAttribute("data-joint"), 0, 0), base = e.getAttribute("transform") || "";
      each(tl, function (t) { e.setAttribute("transform", base + " rotate(" + r2((o.amount || 3) * (wave(t, T, i * 0.19) + 0.4 * wave(t, T * 0.43, i * 0.31))) + " " + j[0] + " " + j[1] + ")"); });
    });
  }
  /* Move a prop with cartoon weight: x, y, rotate, scale and opacity are changes from how it is drawn. */
  function prop(tl, target, keys, o) {
    o = o || {}; var e = one(target), base = e.getAttribute("transform") || "", j = o.joint || pair(e.getAttribute("data-joint"), 0, 0), T = { x: new Track(0), y: new Track(0), rotate: new Track(0), scale: new Track(1), opacity: new Track(1) };
    keys.forEach(function (k) { for (var c in T) if (k[c] !== undefined) T[c].key(k.t, k.dur === undefined ? 0.4 : k.dur, k[c], k.ease || "act"); });
    each(tl, function (t) {
      e.setAttribute("transform", "translate(" + r2(T.x.at(t)) + "," + r2(T.y.at(t)) + ") " + base + " rotate(" + r2(T.rotate.at(t)) + " " + j[0] + " " + j[1] + ") translate(" + j[0] + "," + j[1] + ") scale(" + T.scale.at(t).toFixed(4) + ") translate(" + -j[0] + "," + -j[1] + ")");
      e.setAttribute("opacity", r2(clamp(T.opacity.at(t), 0, 1)));
    });
  }
  function caption(tl, target, t0, t1) {
    var e = one(target);
    each(tl, function (t) {
      var a = clamp((t - t0) / 0.4, 0, 1), k = EASE.pop(a);
      e.style.opacity = r2(Math.min(1, a * 2) * clamp((t1 - t) / 0.2, 0, 1)); e.style.transform = "translateY(" + r2(34 * (1 - k)) + "px) scale(" + (0.82 + 0.18 * k).toFixed(3) + ")";
    });
  }
  return {
    actor: function (tl, target, o) { return new Actor(tl, target, o); },
    camera: camera, puff: puff, sparkle: sparkle, pops: pops, weather: weather, sway: sway, prop: prop, caption: caption,
    poses: Object.keys(POSES), feelings: Object.keys(FEELINGS)
  };
})();
