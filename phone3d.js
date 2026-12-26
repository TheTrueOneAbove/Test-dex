// Real-time 3D phones for Monolith: procedural models lit like a studio product shot.
// One WebGL renderer draws every view off screen; each stage gets a plain 2D canvas that the frame is copied into,
// so the Device hero and the connect reveal share one GPU context. Units are millimetres, from the real phones.
// If WebGL is missing or the context is lost, ready() resolves to null / onLost fires and the page uses its CSS phone.
import {
  WebGLRenderer, Scene, PerspectiveCamera, Group, Mesh, Color, Shape, ExtrudeGeometry, LatheGeometry, CircleGeometry,
  PlaneGeometry, SphereGeometry, BoxGeometry, TorusGeometry, MeshPhysicalMaterial, MeshStandardMaterial, MeshBasicMaterial,
  DirectionalLight, PMREMGenerator, CanvasTexture, Vector2, BackSide, ACESFilmicToneMapping, SRGBColorSpace, toCreasedNormals,
} from "./vendor/three.module.min.js";

const REF_H = 172;        // every phone is framed for this height, so an Ultra really looks bigger than an S24
const FOV = 24;           // a long lens, like a product shot: little perspective distortion
const TILT = 7;           // camera elevation in degrees: sees a sliver of the top edge and the floor shadow

/* ---------- geometry helpers ---------- */
// rounded rectangle centred on (x, y); radii [tl, tr, br, bl] or one number
function rrect(w, h, r, x = 0, y = 0, shape = new Shape()) {
  const [tl, tr, br, bl] = (Array.isArray(r) ? r : [r, r, r, r]).map((v) => Math.max(1e-3, Math.min(v, w / 2, h / 2)));
  const x0 = x - w / 2, y0 = y - h / 2, x1 = x + w / 2, y1 = y + h / 2;
  shape.moveTo(x0 + bl, y0);
  shape.lineTo(x1 - br, y0); shape.absarc(x1 - br, y0 + br, br, -Math.PI / 2, 0);
  shape.lineTo(x1, y1 - tr); shape.absarc(x1 - tr, y1 - tr, tr, 0, Math.PI / 2);
  shape.lineTo(x0 + tl, y1); shape.absarc(x0 + tl, y1 - tl, tl, Math.PI / 2, Math.PI);
  shape.lineTo(x0, y0 + bl); shape.absarc(x0 + bl, y0 + bl, bl, Math.PI, Math.PI * 1.5);
  return shape;
}
// A bevelled slab: outer size w x h, thickness `depth` from z=0 to z=depth, edges rounded by `bevel`.
// ExtrudeGeometry grows the outline by the bevel, so the outline is drawn that much smaller.
// seg 1 gives a flat 45deg chamfer (needs a crease below 45deg to stay sharp); bow [kx, ky] tilts the cap normals
// outward per mm from the centre, so a flat glass face shades like a faint dome and reflections sweep instead of flashing.
function slab(w, h, r, depth, bevel, { x = 0, y = 0, seg = 5, bow = null } = {}) {
  const b = Math.min(bevel, depth / 2 - 1e-3, w / 2 - 1e-3, h / 2 - 1e-3);
  const radii = (Array.isArray(r) ? r : [r, r, r, r]).map((v) => Math.max(1e-3, v - b));
  const g = new ExtrudeGeometry(rrect(w - 2 * b, h - 2 * b, radii, x, y), {
    depth: depth - 2 * b, bevelEnabled: b > 0, bevelThickness: b, bevelSize: b, bevelSegments: seg, curveSegments: 20 });
  g.translate(0, 0, b);
  toCreasedNormals(g, seg === 1 ? Math.PI / 6 : Math.PI / 4);   // smooth the bevels and the rounded corners (metal shows every facet)...
  const n = g.attributes.normal, p = g.attributes.position, cap = g.groups[0], [kx, ky] = bow || [0, 0];   // ...but set the caps' normals
  for (let i = cap.start; i < cap.start + cap.count; i++) n.setXYZ(i, kx * (p.getX(i) - x), ky * (p.getY(i) - y), Math.sign(p.getZ(i) - depth / 2) || 1);
  g.normalizeNormals();
  return g;
}
// a lathe around the z axis from [radius, height] points
const lathe = (pts, seg = 48) => new LatheGeometry(pts.map(([r, z]) => new Vector2(r, z)), seg).rotateX(Math.PI / 2);
// a profile corner: points on a quarter arc from (cx+rx... ) used to round lens rims
function arc(cx, cz, rad, a0, a1, n = 5) { const p = []; for (let i = 0; i <= n; i++) { const a = a0 + (a1 - a0) * i / n; p.push([cx + rad * Math.cos(a), cz + rad * Math.sin(a)]); } return p; }

/* ---------- materials ---------- */
const C = (c) => new Color(c);
// Metal albedo is its reflectance, so it can't be near-black or the frame vanishes: titanium black is a dark grey metal, not a hole.
function metalColor(c) { const col = C(c), hsl = {}; col.getHSL(hsl); if (hsl.l < .4) col.setHSL(hsl.h, hsl.s * .5, .4); return col; }
function materials(colors) {
  const frame = metalColor(colors.frame), back = C(colors.back);
  const mats = {
    frame: new MeshStandardMaterial({ color: frame, metalness: 1, roughness: colors.titanium ? .26 : .14 }),
    // frosted (or gloss) glass with no clearcoat: one soft lobe, so the rim lights lay a broad sheen, and it's cheaper
    back: new MeshPhysicalMaterial({ color: back, metalness: 0, roughness: colors.matte ? .3 : .22, ior: 1.9,
      specularIntensity: Math.min(1, .45 + Math.max(back.r, back.g, back.b)) }),   // less on dark backs: a black back stays black under the sheen
    // the front: an off OLED (deep, glossy) inside a bezel band that's a touch lighter and less glossy
    screen: new MeshPhysicalMaterial({ color: 0x000000, metalness: 0, roughness: .05, specularIntensity: .5 }),
    bezel: new MeshPhysicalMaterial({ color: 0x17181c, metalness: 0, roughness: .3, specularIntensity: .7 }),
    blackGlass: new MeshPhysicalMaterial({ color: 0x050506, metalness: 0, roughness: .12, clearcoat: 1, clearcoatRoughness: .04 }),
    black: new MeshStandardMaterial({ color: 0x010101, roughness: .9 }),
    ring: new MeshPhysicalMaterial({ color: colors.ring ? metalColor(colors.ring) : C(0xc9ccd1), metalness: 1, roughness: .16 }),
    darkRing: new MeshPhysicalMaterial({ color: C(0x45474d), metalness: 1, roughness: .25 }),
    lensGlass: new MeshPhysicalMaterial({ color: 0x000000, metalness: 0, roughness: .03, transparent: true, opacity: .45, depthWrite: false }),
    element: new MeshPhysicalMaterial({ color: 0x0a0d16, metalness: .4, roughness: .1, iridescence: .55, iridescenceIOR: 1.5, iridescenceThicknessMinimum: 240, iridescenceThicknessMaximum: 380 }),
    flash: new MeshPhysicalMaterial({ color: 0xf3e9c8, roughness: .45, emissive: 0x2a2416 }),
    shadow: null,
  };
  return mats;
}

/* ---------- camera parts (built in rear-face space: +z out of the back, x to the right as you look at the back) ---------- */
// A lens: a metal ring standing `lift` mm proud, a black throat, coated glass, and a domed element down inside it.
function lens(m, d, { lift = 1.4, ring = m.ring, tele = false } = {}) {
  const g = new Group(), R = d / 2, rw = Math.max(.5, R * .15), ri = R - rw, e = Math.min(.35, rw * .45);
  g.add(new Mesh(lathe([[R - .1, 0], [R, .1], ...arc(R - e, lift - e, e, 0, Math.PI / 2), ...arc(ri + e * .6, lift - e * .6, e * .6, Math.PI / 2, Math.PI), [ri, lift - 1.2]]), ring));
  const throat = new Mesh(new CircleGeometry(ri, 48), m.black); throat.position.z = lift - 1.1; g.add(throat);
  const er = ri * (tele ? .42 : .66);   // a telephoto shows a much smaller window of glass inside the same ring
  const cap = new Mesh(new SphereGeometry(er * 1.6, 40, 12, 0, Math.PI * 2, 0, Math.asin(1 / 1.6)).rotateX(Math.PI / 2), m.element);
  cap.position.z = lift - 1.05 - er * 1.6 * Math.cos(Math.asin(1 / 1.6)); g.add(cap);
  const bezel = new Mesh(new TorusGeometry(er, Math.max(.1, er * .05), 8, 48), m.ring); bezel.position.z = lift - 1.05; g.add(bezel);
  // a shallow domed cover: the softboxes show as curved glints instead of one flat tone
  const dome = []; for (let i = 0; i <= 6; i++) { const q = 1 - i / 6; dome.push([ri * q, .3 * (1 - q * q)]); }
  const glass = new Mesh(lathe(dome), m.lensGlass); glass.position.z = lift - .5; glass.renderOrder = 1; g.add(glass);
  return g;
}
function flash(m, d = 3.6, lift = .5) {
  const g = new Group(), R = d / 2;
  g.add(new Mesh(lathe([[R + .35, 0], [R + .35, lift - .1], [R + .25, lift], [R, lift], [R, lift - .2]], 32), m.darkRing));
  const f = new Mesh(new CircleGeometry(R, 32), m.flash); f.position.z = lift - .15; g.add(f);
  return g;
}
// the Ultra's laser autofocus window: a dark disc in a thin ring
function laser(m, d, ring) { const g = new Group(); g.add(new Mesh(lathe([[d / 2, 0], [d / 2, .5], [d / 2 - .45, .6], [d / 2 - .45, .3]], 40), ring));
  const w = new Mesh(new CircleGeometry(d / 2 - .45, 40), m.blackGlass); w.position.z = .35; g.add(w); return g; }

/* ---------- the phones ---------- */
// [height, width, thickness] in mm, from the makers' spec sheets
const SAMSUNG = {
  21: { base: [151.7, 71.2, 7.9], plus: [161.5, 75.6, 7.8], ultra: [165.1, 75.6, 8.9], fe: [155.7, 74.5, 7.9] },
  22: { base: [146.0, 70.6, 7.6], plus: [157.4, 75.8, 7.6], ultra: [163.3, 77.9, 8.9] },
  23: { base: [146.3, 70.9, 7.6], plus: [157.8, 76.2, 7.6], ultra: [163.4, 78.1, 8.9], fe: [158.0, 76.5, 8.2] },
  24: { base: [147.0, 70.6, 7.6], plus: [158.5, 75.9, 7.7], ultra: [162.3, 79.0, 8.6], fe: [162.0, 77.3, 8.0] },
  25: { base: [146.9, 70.5, 7.2], plus: [158.4, 75.8, 7.3], ultra: [162.8, 77.6, 8.2], edge: [158.2, 75.6, 5.8], fe: [161.3, 76.6, 7.4] },
};
const PIXEL = {
  6: { base: [158.6, 74.8, 8.9], pro: [163.9, 75.9, 8.9], a: [152.2, 71.8, 8.9] },
  7: { base: [155.6, 73.2, 8.7], pro: [162.9, 76.6, 8.9], a: [152.0, 72.9, 9.0] },
  8: { base: [150.5, 70.8, 8.9], pro: [162.6, 76.5, 8.8], a: [152.1, 72.7, 8.9] },
  9: { base: [152.8, 72.0, 8.5], pro: [152.8, 72.0, 8.5], xl: [162.8, 76.6, 8.5], a: [154.7, 73.3, 8.9] },
  10: { base: [152.8, 72.0, 8.6], pro: [152.8, 72.0, 8.6], xl: [162.8, 76.6, 8.5], a: [153.9, 73.0, 9.0] },
};

// spec: everything about the body; parts(): what sits on the back, positioned in mm from the top-left of the back
function specOf(info) {
  const name = info.name || "";
  if (info.brand === "samsung") {
    const g = SAMSUNG[info.gen] || SAMSUNG[24];
    const v = info.tier !== "base" ? info.tier : /\+/.test(name) ? "plus" : /\bFE\b/.test(name) ? "fe" : "base";
    const [h, w, t] = g[v] || g.base, ultra = info.tier === "ultra";
    const boxy = ultra && info.gen >= 22 && info.gen <= 24;
    // S22-S24 Ultra: flat sides, tight corners and a crisp chamfer; the others have rounder corners and sides
    return { h, w, t, r: boxy ? w * .055 : ultra ? w * .125 : info.tier === "edge" ? w * .14 : w * .15,
      bevel: boxy ? .55 : info.gen === 21 ? 1.6 : info.gen <= 23 ? 1.4 : .9, seg: boxy ? 1 : 5, spen: ultra && info.gen >= 22, buttons: "samsung" };
  }
  if (info.brand === "pixel") {
    const g = PIXEL[info.gen] || PIXEL[9];
    const [h, w, t] = (/XL/.test(name) && g.xl) || g[info.tier] || g.base;
    return { h, w, t, r: w * .16, bevel: info.gen <= 7 || (info.gen === 8 && info.tier === "pro") ? 1.6 : .7, buttons: "pixel" };
  }
  const s = info.seed || 1;
  return { h: 148 + s % 9, w: 70 + (s >> 4) % 5, t: 7.4 + ((s >> 8) % 6) / 5, r: (11 + (s >> 12) % 4) * 1, bevel: .8, buttons: "pixel" };
}

function buildBody(m, spec) {
  const { w, h, t, r, bevel } = spec, body = new Group();
  body.add(new Mesh(slab(w, h, r, t, bevel, { seg: spec.seg }), m.frame)).children[0].position.z = -t / 2;
  // glass faces sit just inside the frame's rounded edge
  const inset = bevel * .55 + .15, gt = .5, gw = w - 2 * inset, gh = h - 2 * inset, bow = [.1 / (gw / 2), .1 / (gh / 2)];
  const front = new Mesh(slab(gw, gh, r - inset, gt, .22, { bow }), m.bezel);
  front.position.z = t / 2 - gt + .08; body.add(front);
  // the display itself, a thin bezel in from the glass edge
  const bz = 1.5, screen = new Mesh(slab(gw - 2 * bz, gh - 2 * bz, r - inset - bz, .02, 0, { bow }), m.screen);
  screen.position.z = t / 2 + .08; body.add(screen);
  const back = new Mesh(slab(gw, gh, r - inset, gt, .22, { bow }), m.back);
  back.position.z = -t / 2 - .08; body.add(back);
  // front camera: a punch hole near the top
  const hole = new Mesh(new CircleGeometry(1.45, 32), m.black); hole.position.set(0, h / 2 - 5.2, t / 2 + .11); body.add(hole);
  const holeRing = new Mesh(new TorusGeometry(1.55, .1, 6, 32), m.ring); holeRing.position.copy(hole.position); body.add(holeRing);
  // side keys on the right as you face the screen: Samsung has volume above power, Pixel power above volume
  const key = (y, len) => { const k = new Mesh(slab(t * .42, len, t * .2, .7, .3), m.frame); k.rotation.y = Math.PI / 2; k.position.set(w / 2 - .25, y, 0); body.add(k); };
  if (spec.buttons === "samsung") { key(h / 2 - 38, 22); key(h / 2 - 58, 10); } else { key(h / 2 - 34, 11); key(h / 2 - 54, 22); }
  // bottom edge: a USB-C port, and the S Pen's end on the Ultras
  const port = new Mesh(slab(8.6, 2.6, 1.3, .3, .1), m.black); port.rotation.x = Math.PI / 2; port.position.set(0, -h / 2 + .05, 0); body.add(port);
  if (spec.spen) { const pen = new Mesh(slab(7, 4.6, 2.3, .3, .1), m.darkRing); pen.rotation.x = Math.PI / 2; pen.position.set(-w / 2 + 13, -h / 2 + .06, -.2); body.add(pen); }
  return body;
}

// Things on the back, in the phone's own "em" grid from the old CSS model: 132 units = the phone's width, y down from the top.
function buildRear(m, info, spec, colors) {
  const { w, h } = spec, s = w / 132, rear = new Group(), lift = (o, z) => (o.position.z = z, o);
  const P = (o, x, y, z = 0) => { o.position.set(x * s - w / 2, h / 2 - y * s, z); rear.add(o); return o; };
  const gz = .45;   // back glass surface (rear-space z)
  if (info.brand === "samsung") {
    const ultra = info.tier === "ultra", ring = info.gen === 22 ? m.ring : m.ring;
    if (info.gen === 21) {   // the contour cut: a metal housing that flows out of the frame's top-left corner
      const [hw, hh, radii] = ultra ? [86, 124, [spec.r / s, 12, 26, 2]] : [54, 112, [spec.r / s, 12, 24, 2]];
      const hz = 1.1, house = new Mesh(slab(hw * s, hh * s, radii.map((v) => v * s), hz + gz, .5), m.frame);
      P(house, hw / 2, hh / 2, -.05);
      const on = (o, x, y) => P(o, x, y, gz + hz - .05);
      if (ultra) { [31, 62, 93].forEach((y) => on(lens(m, 26 * s, { lift: .9, ring: m.darkRing }), 25, y));
        on(lens(m, 22 * s, { lift: .9, ring: m.darkRing, tele: true }), 62, 31); on(lens(m, 22 * s, { lift: .9, ring: m.darkRing, tele: true }), 62, 62);
        on(flash(m, 3.2), 62, 86); on(laser(m, 3.4, m.darkRing), 62, 98); }
      else { [27, 56, 85].forEach((y) => on(lens(m, 24 * s, { lift: .8, ring: m.darkRing }), 27, y)); P(flash(m), 66, 22, gz); }
    } else if (ultra) {      // three big lenses down the side; flash, laser AF and the small 3x telephoto beside them
      [28, 62, 96].forEach((y) => P(lens(m, 28 * s, { lift: 1.8, ring }), 26, y, gz));
      P(flash(m, 3.4), 60, 23.5, gz); P(laser(m, 15 * s * .62, ring), 60, 40.5, gz); P(lens(m, 15 * s, { lift: 1.8, ring, tele: true }), 60, 64.5, gz);
    } else {                 // S22 to S25 (and Edge): three floating lenses, each with its own ring
      const d = info.tier === "edge" ? 30 : 26, ys = info.tier === "edge" ? [30, 66] : [29, 62, 95];
      ys.forEach((y) => P(lens(m, d * s, { lift: info.tier === "edge" ? 2.2 : 1.5, ring }), 27, y, gz));
      P(flash(m), info.tier === "edge" ? 58 : 53.5, 27.5, gz);
    }
  } else if (info.brand === "pixel") {
    const g = info.gen, pro = info.tier === "pro", a = info.tier === "a";
    const n = pro || (g >= 10 && !a) ? 3 : 2, dz = a ? 1.0 : 2.4;
    const row = (x0, y, d, gap, ringMat) => { for (let i = 0; i < n; i++) P(lens(m, d * s, { lift: .5, ring: ringMat }), x0 + i * (d + gap), y, gz + dz - .1); };
    if (g === 6 || (g === 7 && a)) {          // a black glass visor right across the back; above it the lighter upper tone
      const bar = new Mesh(slab(w + .2, 34 * s, 2, dz + gz, .9), m.blackGlass); P(bar, 66, 71, 0);
      if (g === 6 && !a) { const up = new Mesh(slab(w - 2.4, 54 * s, [spec.r - 1.2, spec.r - 1.2, .5, .5], .1, .05), new MeshPhysicalMaterial({ color: C(colors.back).lerp(C(0xffffff), .45), roughness: .3, clearcoat: 1, clearcoatRoughness: .06 })); P(up, 66, 27.5, gz - .02); }
      row(18, 71, 21, 6, m.darkRing); P(flash(m, 3.2), 114, 71, gz + dz - .1);
    } else if (g === 7) {                     // an aluminium visor with a black glass window for the lenses
      const bar = new Mesh(slab(w + .2, 34 * s, 2, dz + gz, .9), m.frame); P(bar, 66, 71, 0);
      const win = new Mesh(slab((n * 21 + (n - 1) * 5 + 12) * s, 26 * s, 13 * s, .3, .12), m.blackGlass);
      P(win, 12 + (n * 21 + (n - 1) * 5 + 12) / 2, 71, gz + dz - .2); row(18 + 10.5 - 10.5, 71, 21, 5, m.darkRing); P(flash(m, 3.2), 112, 71, gz + dz - .1);
    } else if (g === 8) {                     // a rounded black bar, lenses in one oval window
      const bar = new Mesh(slab(128 * s, 36 * s, 18 * s, dz + gz, 1.2), m.blackGlass); P(bar, 66, 70, 0);
      row(16, 70, 20, 4, m.darkRing); P(flash(m, 3.2), 108, 70, gz + dz - .1);
      if (pro) P(laser(m, 2.4, m.darkRing), 118, 70, gz + dz - .1);
    } else if (a) {                           // 9a/10a: a near-flush pill in the top-left
      const pill = new Mesh(slab(56 * s, 30 * s, 15 * s, gz + .5, .4), m.blackGlass); P(pill, 40, 30, 0);
      row(25, 30, 19, 6, m.darkRing); P(flash(m, 3.2), 82, 30, gz);
    } else {                                  // 9 and 10: a floating pill island in the body colour, a black window inside
      const iw = n === 3 ? 114 : 96, island = new Mesh(slab(iw * s, 40 * s, 20 * s, dz + gz, 1.3), m.frame); P(island, 10 + iw / 2, 46, 0);
      const ww = n * 20 + (n - 1) * 4 + 10, win = new Mesh(slab(ww * s, 30 * s, 15 * s, .3, .12), m.blackGlass); P(win, 15 + ww / 2, 46, gz + dz - .2);
      row(25, 46, 20, 4, m.darkRing); P(flash(m, 3.2), 10 + iw - 15, 46, gz + dz - .1);
    }
  } else {                                    // Pear: a frosted square bump; the seed varies the lens layout
    const seed = info.seed || 1, k = seed % 3;
    const bump = new Mesh(slab(62 * s, 62 * s, 17 * s, gz + 1.2, .7), m.back); P(bump, 41, 41, 0);
    const z = gz + 1.15;
    if (k === 0) { P(lens(m, 24 * s, { lift: 1 }), 27, 27, z); P(lens(m, 24 * s, { lift: 1 }), 55, 55, z); P(flash(m, 3), 55, 27, z); P(laser(m, 2.6, m.ring), 27, 55, z); }
    else if (k === 1) { P(lens(m, 22 * s, { lift: 1 }), 26, 26, z); P(lens(m, 22 * s, { lift: 1 }), 26, 56, z); P(lens(m, 22 * s, { lift: 1 }), 56, 41, z); P(flash(m, 3), 56, 21, z); }
    else { P(lens(m, 26 * s, { lift: 1 }), 41, 26, z); P(lens(m, 26 * s, { lift: 1 }), 41, 56, z); P(flash(m, 3), 60, 41, z); }
  }
  return rear;
}

function buildPhone(info, colors) {
  const m = materials(colors), spec = specOf(info), phone = new Group();
  phone.add(buildBody(m, spec));
  const rear = buildRear(m, info, spec, colors);
  rear.rotation.y = Math.PI; rear.position.z = -spec.t / 2 - .08;   // rear space: looking at the back, x runs right
  phone.add(rear);
  phone.userData = { spec, mats: m };
  return phone;
}

/* ---------- studio ---------- */
// A dark room with long softboxes: strips either side give the metal frame its bright edge, a big overhead panel
// lays a soft gradient on the glass, and a dim wall behind the camera keeps the front from going dead.
function studio(renderer) {
  const env = new Scene(), lit = (k) => new MeshBasicMaterial({ color: new Color(1, 1, 1).multiplyScalar(k), side: 2 });
  env.add(new Mesh(new BoxGeometry(40, 30, 40), new MeshBasicMaterial({ color: new Color(.018, .019, .021), side: BackSide })));
  const panel = (w, h, k, x, y, z, ry = 0, rx = 0, map) => { const p = new Mesh(new PlaneGeometry(w, h), lit(k)); p.material.map = map; p.position.set(x, y, z); p.rotation.set(rx, ry, 0); env.add(p); };
  // strips fade toward the floor, so the flat frame sides fall off along their length instead of going solid white
  const gc = document.createElement("canvas"); gc.width = 4; gc.height = 256;
  const gx = gc.getContext("2d"), gg = gx.createLinearGradient(0, 0, 0, 256);
  gg.addColorStop(0, "#fff"); gg.addColorStop(.45, "#fff"); gg.addColorStop(.8, "#1a1a1a"); gg.addColorStop(1, "#000"); gx.fillStyle = gg; gx.fillRect(0, 0, 4, 256);
  const fade = new CanvasTexture(gc);
  panel(16, 12, 2.4, 0, 14.5, 2, 0, Math.PI / 2);            // overhead softbox
  panel(2, 22, 6, -12, 2, 4, Math.PI / 2.4, 0, fade);                // key strip, front left
  panel(6, 22, 3.5, 10, 2, -11, -Math.PI / 4.3, 0, fade);              // rim strip, back right
  panel(2.4, 22, 5, 12, 2, 7, -Math.PI / 2.6, 0, fade);              // fill strip, front right
  panel(3, 22, 3.5, -12, 2, -8, Math.PI / 1.6, 0, fade);              // rim strip, back left
  panel(24, 30, .45, 0, 3, 19.5, Math.PI);                   // dim wall behind the camera (full height: its edge would draw a line across the screen)
  // a narrow tilted softbox low in front: at rest the glass back mirrors it as one soft diagonal sheen
  const card = new Mesh(new PlaneGeometry(2, 24), lit(5));
  card.position.set(-9, -1, 12); card.lookAt(0, 0, 0); card.rotateZ(.5); env.add(card);
  panel(24, 8, .25, 0, 3, -19.5);                            // and behind the phone
  const pm = new PMREMGenerator(renderer), tex = pm.fromScene(env, .02).texture;
  pm.dispose(); env.traverse((o) => { o.geometry?.dispose(); o.material?.map?.dispose(); o.material?.dispose(); });
  return tex;
}
function shadowTexture() {
  const c = document.createElement("canvas"); c.width = c.height = 128;
  const x = c.getContext("2d"), g = x.createRadialGradient(64, 64, 0, 64, 64, 64);
  g.addColorStop(0, "rgba(0,0,0,1)"); g.addColorStop(.35, "rgba(0,0,0,.55)"); g.addColorStop(.7, "rgba(0,0,0,.14)"); g.addColorStop(1, "rgba(0,0,0,0)");
  x.fillStyle = g; x.fillRect(0, 0, 128, 128);
  const t = new CanvasTexture(c); t.colorSpace = SRGBColorSpace; return t;
}

/* ---------- renderer + views ---------- */
let R = null, envTex = null, shadowTex = null, dead = false, light = null, maxPx = Infinity;
const views = new Set();

function makeScene(info, colors) {
  const scene = new Scene(); scene.environment = envTex; scene.environmentIntensity = 1;
  const key = new DirectionalLight(0xffffff, 1); key.position.set(-.6, 1, .9); scene.add(key);
  const phone = buildPhone(info, colors), { h, w, t } = phone.userData.spec;
  const pivot = new Group(); pivot.add(phone); scene.add(pivot);
  // contact shadow: a wide soft pool that stays put, and a tight one that turns with the phone
  const floorY = -h / 2 - 4;
  const pool = new Mesh(new PlaneGeometry(1, 1).rotateX(-Math.PI / 2), new MeshBasicMaterial({ map: shadowTex, transparent: true, opacity: .55, depthWrite: false, toneMapped: false }));
  pool.scale.set(w * 1.9, 1, w * .6); pool.position.y = floorY; scene.add(pool);
  const tight = new Mesh(pool.geometry, new MeshBasicMaterial({ map: shadowTex, transparent: true, opacity: .8, depthWrite: false, toneMapped: false }));
  tight.scale.set(w * 1.15, 1, t * 5); tight.position.y = floorY + .01; scene.add(tight);
  const camera = new PerspectiveCamera(FOV, 1, 50, 2000);
  const dist = (REF_H * 1.28) / (2 * Math.tan(FOV * Math.PI / 360)), el = TILT * Math.PI / 180, ty = -5;
  camera.position.set(0, ty + dist * Math.sin(el), dist * Math.cos(el)); camera.lookAt(0, ty, 0);
  return { scene, camera, pivot, tight, phone };
}

function dispose3(obj) { obj.traverse((o) => { o.geometry?.dispose(); if (o.material && o.material.map !== shadowTex) o.material.dispose(); else o.material?.dispose(); }); }

function draw(v) {
  if (!v.ready || !v.visible || dead) return;
  for (const o of views) if (o !== v && o.exclusive && o.visible && o.ready) { v.dirty = true; return; }   // the reveal covers the hero
  // supersample at 2x (the glass/frame seam is jagged at 1x); software GL is capped near 170k pixels to stay ~20ms a draw
  const cw = v.host.clientWidth, ch = v.host.clientHeight, dpr = Math.min(2, Math.max(1, Math.sqrt(maxPx / Math.max(1, cw * ch))));
  const W = Math.max(1, Math.round(cw * dpr)), H = Math.max(1, Math.round(ch * dpr));
  if (v.canvas.width !== W || v.canvas.height !== H) { v.canvas.width = W; v.canvas.height = H; v.camera.aspect = W / H; v.camera.updateProjectionMatrix(); }
  const size = R.getSize(new Vector2());
  if (size.x !== W || size.y !== H) R.setSize(W, H, false);   // exact size: a leftover big buffer costs every small draw
  const CH = R.domElement.height;
  R.setViewport(0, 0, W, H); R.setScissor(0, 0, W, H); R.setScissorTest(true);
  const t0 = performance.now();
  R.render(v.scene, v.camera);
  v.ctx.clearRect(0, 0, W, H); v.ctx.drawImage(R.domElement, 0, CH - H, W, H, 0, 0, W, H);
  v.frameMs = performance.now() - t0; v.dirty = false;
}

function lost() {
  if (dead) return; dead = true;
  for (const v of [...views]) { const cb = v.onLost; v.dispose(); cb?.(); }
}

// mount(host, info, colors, opts) -> { pose(rx, ry) degrees, dispose() } or null when 3D isn't available
function mount(host, info, colors, { onLost, exclusive = false } = {}) {
  if (dead || !R) return null;
  const canvas = document.createElement("canvas"); canvas.className = "phone3d"; canvas.style.cssText = "display:block;width:100%;height:100%"; canvas.setAttribute("role", "img"); canvas.setAttribute("aria-label", info.name || "Phone");
  host.replaceChildren(canvas);
  const v = { host, canvas, ctx: canvas.getContext("2d"), exclusive, onLost, visible: true, ready: false, dirty: true, rx: 0, ry: 0, ...makeScene(info, colors) };
  const io = new IntersectionObserver((es) => { v.visible = es.at(-1).isIntersecting; if (v.visible && v.dirty) draw(v); }); io.observe(host);
  const ro = new ResizeObserver(() => { v.dirty = true; draw(v); }); ro.observe(host);
  v.pose = (rx, ry) => {
    if (rx === v.rx && ry === v.ry && !v.dirty) return;
    v.rx = rx; v.ry = ry; const r = ry * Math.PI / 180;
    v.pivot.rotation.set(-rx * Math.PI / 180, r, 0, "YXZ"); v.tight.rotation.y = r; v.dirty = true; draw(v);
  };
  v.dispose = () => { if (!views.delete(v)) return; io.disconnect(); ro.disconnect(); dispose3(v.scene); canvas.remove();
    for (const o of views) if (o.dirty) draw(o); };   // the reveal is gone: the hero it covered may be at rest, with no pose() coming
  views.add(v);
  // compile off the main thread where the browser can (KHR_parallel_shader_compile), then show
  R.compileAsync(v.scene, v.camera).catch(() => {}).then(() => { if (!views.has(v)) return; v.ready = true; v.dirty = true; draw(v); });
  return v;
}

function init() {
  try {
    const canvas = document.createElement("canvas");
    // get the context ourselves: a failed attempt inside three logs console errors
    const context = canvas.getContext("webgl2", { antialias: true, alpha: true, depth: true, stencil: false, premultipliedAlpha: true, powerPreference: "low-power" });
    if (!context) return null;
    R = new WebGLRenderer({ canvas, context, antialias: true, alpha: true });
  } catch { R = null; return null; }
  if (!R.getContext()) { R = null; return null; }
  const gl = R.getContext(), dbg = gl.getExtension("WEBGL_debug_renderer_info");
  if (/SwiftShader|llvmpipe|Basic Render/i.test(dbg ? gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) : "")) maxPx = 170000;
  R.setPixelRatio(1); R.toneMapping = ACESFilmicToneMapping; R.toneMappingExposure = 1.05; R.outputColorSpace = SRGBColorSpace;
  R.setClearColor(0x000000, 0);
  R.domElement.addEventListener("webglcontextlost", lost);
  envTex = studio(R); shadowTex = shadowTexture();
  return api;
}

const api = { mount, views };
let readyP = null;
// resolves to the API once the renderer and studio exist, or null if WebGL is unavailable; never rejects
export function ready() { return readyP ||= Promise.resolve().then(init).catch(() => null); }
export { mount };
