import * as THREE from "three";

const SRGB = THREE.SRGBColorSpace;
const TARGET = new THREE.Vector3(0, .95, 0.25);

function paint(w, h, draw, srgb = true) {
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  draw(c.getContext("2d"), w, h);
  const t = new THREE.CanvasTexture(c);
  t.anisotropy = 8;
  if (srgb) t.colorSpace = SRGB;
  return t;
}

const woodTexture = () => paint(1024, 1024, (ctx) => {
  const g = ctx.createLinearGradient(0, 0, 1024, 1024);
  g.addColorStop(0, "#36160c"); g.addColorStop(.5, "#291008"); g.addColorStop(1, "#1f0b05");
  ctx.fillStyle = g; ctx.fillRect(0, 0, 1024, 1024);
  for (let y = 0; y < 1024; y += 2) {
    const tone = (Math.sin(y * .045 + (Math.sin(y * .018) * 18 + Math.cos(y * .006) * 28) * .05) + 1) / 2;
    ctx.strokeStyle = tone > .55 ? `rgba(88,34,16,${.14 + tone * .14})` : `rgba(18,6,3,${.18 + (1 - tone) * .18})`;
    ctx.lineWidth = 1.6 + tone * 1.4;
    ctx.beginPath(); ctx.moveTo(0, y);
    for (let x = 0; x <= 1024; x += 64) ctx.lineTo(x, y + Math.sin((x + y * .4) * .012) * 10);
    ctx.stroke();
  }
});

const brassTexture = () => paint(512, 512, (ctx) => {
  ctx.fillStyle = "#cfa349"; ctx.fillRect(0, 0, 512, 512);
  for (let i = 0; i < 900; i++) {
    const y = Math.random() * 512;
    ctx.strokeStyle = Math.random() > .5 ? "rgba(255,236,178,.14)" : "rgba(84,58,16,.14)";
    ctx.lineWidth = .8 + Math.random() * .9;
    ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(512, y + (Math.random() - .5) * 2); ctx.stroke();
  }
});

const grilleTexture = () => paint(512, 512, (ctx) => {
  const c = 256;
  const g = ctx.createRadialGradient(c, c, 20, c, c, 256);
  g.addColorStop(0, "#0a0a0b"); g.addColorStop(.82, "#050506"); g.addColorStop(1, "#121110");
  ctx.fillStyle = g; ctx.fillRect(0, 0, 512, 512);
  ctx.strokeStyle = "#24211e"; ctx.lineWidth = 5;
  ctx.beginPath(); ctx.arc(c, c, 232, 0, Math.PI * 2); ctx.stroke();
  [[0, 1, 13], [54, 6, 12], [108, 12, 12], [162, 18, 11]].forEach(([r, n, hr]) => {
    for (let i = 0; i < n; i++) {
      const a = (i / n) * Math.PI * 2, x = c + Math.cos(a) * r, y = c + Math.sin(a) * r;
      ctx.fillStyle = "#201e1c"; ctx.beginPath(); ctx.arc(x, y, hr + 2.5, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = "#010101"; ctx.beginPath(); ctx.arc(x, y, hr, 0, Math.PI * 2); ctx.fill();
    }
  });
});

const DIAL_FIRST = 13, DIAL_STEP = 154 / 9;
const FINGER_STOP = -8;
const DIAL = [1, 2, 3, 4, 5, 6, 7, 8, 9, 0].map((digit, i) => ({
  digit, pulses: i + 1,
  rad: THREE.MathUtils.degToRad(DIAL_FIRST + DIAL_STEP * i),
  maxTravelRad: THREE.MathUtils.degToRad(DIAL_FIRST + DIAL_STEP * i - FINGER_STOP),
}));
const PLATE_R = .855, WHEEL_R = .825, ORBIT = .575, HOLE_R = .082;

const plateTexture = () => paint(1024, 1024, (ctx, size) => {
  const c = size / 2, px = c / PLATE_R;
  const g = ctx.createRadialGradient(c, c - 80, 40, c, c - 80, 500);
  g.addColorStop(0, "#fcf6e8"); g.addColorStop(.75, "#f2e4c8"); g.addColorStop(1, "#dec9a0");
  ctx.fillStyle = g; ctx.fillRect(0, 0, size, size);
  // Full ring of 21 discs (1-9,0 repeating) so every hole always shows a number while the plate turns
  Array.from({ length: 21 }, (_, i) => ({ digit: ((i % 10) + 1) % 10, rad: THREE.MathUtils.degToRad(DIAL_FIRST + DIAL_STEP * i) })).forEach(({ digit, rad }) => {
    const x = c + Math.cos(rad) * ORBIT * px, y = c - Math.sin(rad) * ORBIT * px, r = HOLE_R * px * .98;
    ctx.fillStyle = "#fffdf8"; ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = "#2b2118"; ctx.lineWidth = 3;
    ctx.beginPath(); ctx.arc(x, y, r * .9, 0, Math.PI * 2); ctx.stroke();
    ctx.fillStyle = "#110d0a"; ctx.font = 'bold 58px Georgia, "Times New Roman", serif';
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillText(String(digit), x, y + (digit === 0 ? -5 : 2));
    if (digit === 0) {
      ctx.fillStyle = "#8f241e"; ctx.font = 'bold 11px "Courier New", monospace';
      ctx.fillText("BELL", x, y + 24);
    }
  });
});

const labelTexture = () => paint(512, 512, (ctx) => {
  const c = 256;
  const g = ctx.createRadialGradient(c, c, 20, c, c, 250);
  g.addColorStop(0, "#f9f1df"); g.addColorStop(.85, "#e8d7b6"); g.addColorStop(1, "#c8b084");
  ctx.fillStyle = g; ctx.fillRect(0, 0, 512, 512);
  ctx.strokeStyle = "#1f1914"; ctx.lineWidth = 6;
  ctx.beginPath(); ctx.arc(c, c, 224, 0, Math.PI * 2); ctx.stroke();
  ctx.strokeStyle = "#8f241e"; ctx.lineWidth = 2.5;
  ctx.beginPath(); ctx.arc(c, c, 210, 0, Math.PI * 2); ctx.stroke();
  ctx.textAlign = "center"; ctx.textBaseline = "middle";
  ctx.fillStyle = "#18130f"; ctx.font = "bold 42px Georgia, serif"; ctx.fillText("YOJANA MITRA", c, c - 25);
  ctx.fillStyle = "#8f241e"; ctx.font = 'bold 46px "Courier New", monospace'; ctx.fillText("8-1947", c, c + 42);
});

function roundedRect(w, h, r) {
  const s = new THREE.Shape(), x = -w / 2, y = -h / 2;
  s.moveTo(x + r, y); s.lineTo(x + w - r, y); s.quadraticCurveTo(x + w, y, x + w, y + r);
  s.lineTo(x + w, y + h - r); s.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
  s.lineTo(x + r, y + h); s.quadraticCurveTo(x, y + h, x, y + h - r);
  s.lineTo(x, y + r); s.quadraticCurveTo(x, y, x + r, y);
  return s;
}

function semicircle(r) {
  const s = new THREE.Shape();
  s.moveTo(r, 0); s.absarc(0, 0, r, 0, Math.PI, false); s.lineTo(-r, 0); s.lineTo(r, 0);
  return s;
}

function extrude(shape, depth, bevel, segs = 8, curve = 24) {
  return new THREE.ExtrudeGeometry(shape, {
    depth, bevelEnabled: true, bevelSegments: segs, steps: 1,
    bevelSize: bevel, bevelThickness: bevel, curveSegments: curve,
  });
}

function environment(renderer) {
  const pmrem = new THREE.PMREMGenerator(renderer);
  const env = new THREE.Scene();
  env.background = new THREE.Color(0x010101);
  const card = (w, h, color, pos, flat) => {
    const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h),
      new THREE.MeshBasicMaterial({ color, side: THREE.DoubleSide }));
    m.position.set(...pos);
    if (flat) m.rotation.x = Math.PI / 2; else m.lookAt(0, 0, 0);
    env.add(m);
  };
  card(3.6, 2.2, new THREE.Color(2.6, 1.95, 1.3), [-4.6, 4.8, 2.8]);
  card(3.8, 1.3, new THREE.Color(.95, .76, .54), [0, 6.8, -.5], true);
  card(3, 3, new THREE.Color(.72, .96, 1.35), [5.4, 3.4, -2.2]);
  card(5, 2, new THREE.Color(1.4, 1.1, .8), [0, 2.5, 6]);
  const texture = pmrem.fromScene(env, .02).texture;
  pmrem.dispose();
  return texture;
}

export async function mountPhone(wrapper, handlers = {}) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 2));
  renderer.outputColorSpace = SRGB;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.1;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  wrapper.append(renderer.domElement);

  const scene = new THREE.Scene();
  renderer.setClearColor(0x000000, 0);
  const camera = new THREE.PerspectiveCamera(36, 1, .1, 60);

  scene.add(new THREE.HemisphereLight(0xfff4e6, 0x1a1512, .55));
  const key = new THREE.DirectionalLight(0xffeccf, 2.4);
  key.position.set(-3, 5.5, 4);
  key.castShadow = true;
  key.shadow.mapSize.set(2048, 2048);
  Object.assign(key.shadow.camera, { left: -5, right: 5, top: 5, bottom: -5, near: 1, far: 16 });
  key.shadow.bias = -.0004;
  key.shadow.normalBias = .02;
  scene.add(key);
  const rim = new THREE.DirectionalLight(0x88b0d8, 1.1);
  rim.position.set(3.6, 3.4, -2.5);
  scene.add(rim);
  const fill = new THREE.DirectionalLight(0xfff0d8, .7);
  fill.position.set(1, 2.5, 6);
  scene.add(fill);

  const envMap = environment(renderer);
  const brushed = brassTexture();
  const std = (o) => new THREE.MeshStandardMaterial({ envMap, ...o });
  const bakelite = new THREE.MeshPhysicalMaterial({
    color: 0x1e1e22, roughness: .2, metalness: 0, clearcoat: 1, clearcoatRoughness: .05,
    envMap, envMapIntensity: 1.1,
  });
  const brass = std({ color: 0xffffff, map: brushed, roughness: .38, metalness: .55, envMapIntensity: 1.25 });
  const polished = std({ color: 0xffffff, map: brushed, roughness: .26, metalness: .6, envMapIntensity: 1.5 });
  const grille = std({ map: grilleTexture(), roughness: .34, metalness: .05, envMapIntensity: .45 });

  // Soft contact shadow only: no desk, blotter or lamp
  const ground = new THREE.Mesh(new THREE.PlaneGeometry(30, 30), new THREE.ShadowMaterial({ opacity: .55 }));
  ground.rotation.x = -Math.PI / 2; ground.receiveShadow = true; scene.add(ground);

  // Phone
  const root = new THREE.Group();
  root.position.set(0, .018, .25);
  scene.add(root);
  const add = (geo, mat, pos, shadow = true) => {
    const m = new THREE.Mesh(geo, mat);
    m.position.set(...pos); m.castShadow = shadow; m.receiveShadow = true;
    root.add(m); return m;
  };
  [[-.95, -1.05], [.95, -1.05], [-.95, 1.05], [.95, 1.05]].forEach(([x, z]) =>
    add(new THREE.CylinderGeometry(.14, .16, .04, 24), bakelite, [x, .02, z], false));

  const flat = (w, h, r, depth, bevel, mat, y, z) => {
    const g = extrude(roundedRect(w, h, r), depth, bevel, 8);
    g.rotateX(Math.PI / 2);
    return add(g, mat, [0, y, z]);
  };
  flat(2.44, 2.86, .28, .15, .04, bakelite, .21, .06);
  flat(2.40, 2.82, .27, .032, .015, brass, .255, .06);
  flat(2.16, 2.54, .26, .16, .04, bakelite, .41, .02);

  const bodyGeo = extrude(roundedRect(1.94, 2.22, .28), .86, .09, 10, 28);
  bodyGeo.rotateX(Math.PI / 2);
  const bp = bodyGeo.attributes.position;
  for (let i = 0; i < bp.count; i++) {
    const x = bp.getX(i), y = bp.getY(i), z = bp.getZ(i);
    const h = THREE.MathUtils.clamp((y + .95) / 1.04, 0, 1);
    bp.setXYZ(i, x * THREE.MathUtils.lerp(1, .88, h), y,
      z * THREE.MathUtils.lerp(1, .52, h) + THREE.MathUtils.lerp(0, -.52, h));
  }
  bodyGeo.computeVertexNormals();
  add(bodyGeo, bakelite, [0, 1.25, -.04]);

  // Cradle pylons + hook plungers
  const CZ = -.52;
  const pylon = (x) => {
    const s = new THREE.Shape();
    s.moveTo(-.34, 0); s.lineTo(.34, 0); s.lineTo(.24, .51);
    s.quadraticCurveTo(.23, .54, .18, .54); s.quadraticCurveTo(.135, .54, .125, .5);
    s.quadraticCurveTo(.095, .355, 0, .355); s.quadraticCurveTo(-.095, .355, -.125, .5);
    s.quadraticCurveTo(-.135, .54, -.18, .54); s.quadraticCurveTo(-.23, .54, -.24, .51);
    s.lineTo(-.34, 0);
    const g = extrude(s, .15, .022, 5, 24);
    g.translate(0, 0, -.075); g.rotateY(Math.PI / 2);
    const p = g.attributes.position;
    for (let i = 0; i < p.count; i++) {
      const h = THREE.MathUtils.clamp(p.getY(i) / .56, 0, 1);
      p.setX(i, p.getX(i) * THREE.MathUtils.lerp(1.16, .88, h));
    }
    g.computeVertexNormals();
    add(g, bakelite, [x, 1.31, CZ]);
  };
  pylon(-.43); pylon(.43);
  const plungers = [-.11, .11].map((x) => {
    add(new THREE.CylinderGeometry(.068, .08, .032, 20), brass, [x, 1.355, CZ], false);
    return add(new THREE.CylinderGeometry(.042, .046, .22, 18), polished, [x, 1.33, CZ], false);
  });

  // Handset
  const handset = new THREE.Group();
  const restPos = new THREE.Vector3(0, 1.755, CZ), restRot = new THREE.Euler(0, 0, 0);
  const liftPos = new THREE.Vector3(-1.82, 2.15, .18), liftRot = new THREE.Euler(.32, .42, -.48);
  handset.position.copy(restPos);
  root.add(handset);

  const curve = new THREE.CatmullRomCurve3([
    [-1.12, -.24, .03], [-1.02, -.02, .015], [-.74, .045, 0], [-.43, .03, 0], [0, .075, 0],
    [.43, .03, 0], [.74, .045, 0], [1.04, -.02, 0], [1.13, -.22, 0],
  ].map((a) => new THREE.Vector3(...a)));
  const hg = new THREE.TubeGeometry(curve, 64, .115, 28, false);
  const hp = hg.attributes.position;
  for (let i = 0; i < hp.count; i++) {
    const x = hp.getX(i), y = hp.getY(i), z = hp.getZ(i);
    const c = curve.getPointAt(THREE.MathUtils.clamp((x + 1.13) / 2.26, 0, 1));
    const e = Math.abs(x) / 1.13;
    const flare = 1 + Math.pow(e, 2.4) * .65;
    hp.setXYZ(i, c.x + (x - c.x) * flare,
      c.y + (y - c.y) * THREE.MathUtils.lerp(.92, 1.25, e * e),
      c.z + (z - c.z) * THREE.MathUtils.lerp(1.12, 1.38, e * e));
  }
  hg.computeVertexNormals();
  const tube = new THREE.Mesh(hg, bakelite);
  tube.castShadow = true; handset.add(tube);

  const bell = (pos, rz, rx, dome, body, steps, grilleY, rDome) => {
    const g = new THREE.Group();
    g.position.set(...pos); g.rotation.set(rx, 0, rz); handset.add(g);
    const parts = [
      [new THREE.SphereGeometry(rDome, 36, 24, 0, Math.PI * 2, 0, Math.PI * .55), dome],
      [new THREE.CylinderGeometry(rDome, rDome + .01, body[0], 40), body[1]],
      ...steps.map(([r1, r2, h, y]) => [new THREE.CylinderGeometry(r1, r2, h, 40), y]),
    ];
    parts.forEach(([geo, y]) => {
      const m = new THREE.Mesh(geo, bakelite); m.position.y = y; m.castShadow = true; g.add(m);
    });
    const face = new THREE.Mesh(new THREE.CircleGeometry(rDome - .01, 40), grille);
    face.rotation.x = Math.PI / 2; face.position.y = grilleY; g.add(face);
  };
  bell([-1.12, -.23, .03], -.34, .06, .02, [.16, -.06],
    [[.302, .302, .032, -.145], [.288, .282, .038, -.178]], -.198, .285);
  bell([1.13, -.21, 0], .03, 0, .03, [.24, -.09],
    [[.326, .326, .036, -.215], [.308, .302, .044, -.252]], -.275, .305);

  // Coiled cord
  const cordMat = new THREE.MeshPhysicalMaterial({ color: 0x050506, roughness: .3, clearcoat: .45, clearcoatRoughness: .14, envMap, envMapIntensity: .5 });
  let cord = null;
  function rebuildCord() {
    if (cord) { root.remove(cord); cord.geometry.dispose(); }
    const exit = new THREE.Vector3(-1.28, -.06, .02).applyEuler(handset.rotation).add(handset.position);
    const drop = Math.min(.45, exit.y * .42);
    const spine = new THREE.CatmullRomCurve3([
      exit.clone(),
      new THREE.Vector3(exit.x - .06, (exit.y + drop) * .55, exit.z + .02),
      new THREE.Vector3(-1.34, .16, -.05), new THREE.Vector3(-1.52, .042, .18),
      new THREE.Vector3(-1.42, .038, -.12), new THREE.Vector3(-1.05, .28, -.35),
    ]);
    const pts = [];
    for (let i = 0; i <= 170; i++) {
      const t = i / 170, pt = spine.getPointAt(t), tan = spine.getTangentAt(t).normalize();
      const ref = Math.abs(tan.y) < .9 ? new THREE.Vector3(0, 1, 0) : new THREE.Vector3(1, 0, 0);
      const n = new THREE.Vector3().crossVectors(tan, ref).normalize();
      const b = new THREE.Vector3().crossVectors(tan, n).normalize();
      const env = Math.sin(Math.min(1, t * 14) * Math.PI / 2) * Math.sin(Math.min(1, (1 - t) * 14) * Math.PI / 2);
      const a = t * Math.PI * 48;
      pt.add(n.multiplyScalar(Math.cos(a) * .038 * env)).add(b.multiplyScalar(Math.sin(a) * .038 * env));
      pt.y = Math.max(.022, pt.y);
      pts.push(pt);
    }
    cord = new THREE.Mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts), 180, .019, 8, false), cordMat);
    cord.castShadow = true;
    root.add(cord);
  }
  rebuildCord();

  // Rotary dial
  const dial = new THREE.Group();
  dial.position.set(0, .46, 1.18); dial.rotation.x = -.68; root.add(dial);
  const housing = new THREE.Mesh(extrude(semicircle(.91), .1, .02, 4, 56), bakelite);
  housing.position.z = -.125; housing.castShadow = true; dial.add(housing);
  const ringPts = [];
  for (let i = 0; i <= 48; i++) {
    const a = (i / 48) * Math.PI;
    ringPts.push(new THREE.Vector3(Math.cos(a) * .88, Math.sin(a) * .88, .016));
  }
  ringPts.push(new THREE.Vector3(0, 0, .016));
  dial.add(new THREE.Mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3(ringPts, true), 96, .022, 12, true), brass));

  // Brass cover with finger holes is FIXED. The white numbered plate underneath rotates.
  scene.updateMatrixWorld(true);
  const clip = new THREE.Plane().setFromNormalAndCoplanarPoint(
    new THREE.Vector3(0, 1, 0).transformDirection(dial.matrixWorld),
    new THREE.Vector3().setFromMatrixPosition(dial.matrixWorld));
  renderer.localClippingEnabled = true;

  const wheel = new THREE.Group();
  wheel.position.z = .002; dial.add(wheel);
  const plateGeo = new THREE.CircleGeometry(.83, 72);
  const pu = plateGeo.attributes.uv, pq = plateGeo.attributes.position;
  for (let i = 0; i < pu.count; i++) pu.setXY(i, .5 + pq.getX(i) / (PLATE_R * 2), .5 + pq.getY(i) / (PLATE_R * 2));
  wheel.add(new THREE.Mesh(plateGeo, new THREE.MeshBasicMaterial({ map: plateTexture(), toneMapped: false, clippingPlanes: [clip] })));

  const coverShape = semicircle(WHEEL_R);
  DIAL.forEach(({ rad }) => {
    const hole = new THREE.Path();
    hole.absarc(Math.cos(rad) * ORBIT, Math.sin(rad) * ORBIT, HOLE_R, 0, Math.PI * 2, true);
    coverShape.holes.push(hole);
  });
  const cover = new THREE.Mesh(extrude(coverShape, .014, .003, 2, 56), brass);
  cover.position.z = .012; cover.receiveShadow = true; dial.add(cover);

  const holeTargets = [];
  DIAL.forEach((item) => {
    const x = Math.cos(item.rad) * ORBIT, y = Math.sin(item.rad) * ORBIT;
    const rim = new THREE.Mesh(new THREE.TorusGeometry(HOLE_R + .004, .009, 12, 28), polished);
    rim.position.set(x, y, .031); dial.add(rim);
    const hit = new THREE.Mesh(new THREE.CircleGeometry(HOLE_R * 1.15, 24), new THREE.MeshBasicMaterial({ visible: false, side: THREE.DoubleSide }));
    hit.position.set(x, y, .033); hit.userData.item = item; dial.add(hit); holeTargets.push(hit);
  });

  const bezel = new THREE.Mesh(extrude(semicircle(.28), .014, .004, 2, 44), polished);
  bezel.position.set(0, .008, .034); dial.add(bezel);
  const cardGeo = new THREE.ShapeGeometry(semicircle(.26), 40);
  const cu = cardGeo.attributes.uv, cp = cardGeo.attributes.position;
  for (let i = 0; i < cu.count; i++) cu.setXY(i, .5 + cp.getX(i) / .52, .35 + cp.getY(i) / .52);
  const card = new THREE.Mesh(cardGeo, new THREE.MeshBasicMaterial({ map: labelTexture(), toneMapped: false }));
  card.position.set(0, .012, .054); dial.add(card);

  // Fixed camera: no orbit, no parallax, no tilt
  function resize() {
    const { width: w, height: h } = wrapper.getBoundingClientRect();
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    const aspect = w / h, span = 2 * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2));
    const [needW, needH] = aspect < 1 ? [4.8, 3.5] : [5.6, 3.4];
    const dist = Math.max(needH / span, needW / (aspect * span));
    camera.aspect = aspect;
    camera.position.set(0, TARGET.y + Math.sin(.42) * dist, TARGET.z + Math.cos(.42) * dist);
    camera.lookAt(TARGET);
    camera.updateProjectionMatrix();
  }
  new ResizeObserver(resize).observe(wrapper);
  resize();

  // Procedural sounds (same recipe as the original switchboard model)
  let ac = null, master = null;
  const audio = () => {
    if (!ac) {
      const A = window.AudioContext || window.webkitAudioContext;
      if (!A) return null;
      ac = new A(); master = ac.createGain(); master.gain.value = .8; master.connect(ac.destination);
    }
    if (ac.state === "suspended") ac.resume().catch(() => {});
    return ac;
  };
  function blip(type, f0, f1, dur, vol, delay = 0) {
    const c = audio(); if (!c) return;
    const t = c.currentTime + delay, o = c.createOscillator(), g = c.createGain();
    o.type = type; o.frequency.setValueAtTime(f0, t); o.frequency.exponentialRampToValueAtTime(f1, t + dur);
    g.gain.setValueAtTime(vol, t); g.gain.exponentialRampToValueAtTime(.001, t + dur);
    o.connect(g); g.connect(master); o.start(t); o.stop(t + dur + .01);
  }
  const tick = (k = 1) => blip("triangle", 2150 * k, 680, .016, .08);
  const clack = () => { blip("sine", 1840, 1730, .048, .24); blip("sine", 4120, 3870, .048, .14); };
  const relay = (i) => { blip("square", 920 + (i % 3) * 35, 240, .02, .16); };
  const clunk = (up) => { blip("triangle", up ? 210 : 175, 68, .095, .35); blip("sine", up ? 1580 : 1320, 980, .07, .12, .015); };

  // Physical rotary dial (ported from the original: raycast, plane projection, detent, governor return)
  const ray = new THREE.Raycaster(), ndc = new THREE.Vector2(), plane = new THREE.Plane();
  const hitPt = new THREE.Vector3(), cW = new THREE.Vector3(), nW = new THREE.Vector3();
  const P = { state: "idle", item: null, angle: 0, vel: 0, lastPtr: 0, maxReached: 0, stopped: false, step: 0, pulses: 0, expected: 0 };
  let offHook = false, handsetP = 0, hover = false;

  function setNdc(e) {
    const r = renderer.domElement.getBoundingClientRect();
    ndc.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
  }
  function pointerAngle() {
    dial.updateMatrixWorld(true);
    cW.set(0, 0, .048).applyMatrix4(dial.matrixWorld);
    nW.set(0, 0, 1).transformDirection(dial.matrixWorld).normalize();
    plane.setFromNormalAndCoplanarPoint(nW, cW);
    ray.setFromCamera(ndc, camera);
    if (!ray.ray.intersectPlane(plane, hitPt)) return null;
    const l = dial.worldToLocal(hitPt.clone());
    return Math.atan2(l.y, l.x);
  }
  const wrap = (d) => { while (d > Math.PI) d -= Math.PI * 2; while (d < -Math.PI) d += Math.PI * 2; return d; };

  function setOffHook(on, sound = true) {
    if (offHook === on) return;
    offHook = on;
    if (sound) clunk(on);
  }

  function release() {
    const item = P.item;
    if (!item) { P.state = "idle"; return; }
    const lead = THREE.MathUtils.degToRad(DIAL_FIRST - FINGER_STOP), step = THREE.MathUtils.degToRad(DIAL_STEP);
    let wound = 0;
    if (P.angle >= item.maxTravelRad - .04) wound = item.pulses;
    else if (P.angle >= lead - step * .35) wound = Math.min(item.pulses, 1 + Math.max(0, Math.floor((P.angle - lead + step * .35) / step)));
    P.vel = 0; P.pulses = 0;
    if (wound < 1) { P.state = "returning"; P.expected = 0; return; }
    P.item = DIAL.find((d) => d.digit === (wound === 10 ? 0 : wound)) || item;
    P.state = "returning"; P.expected = wound;
  }

  function autoDial(digit) {
    if (P.state !== "idle") return;
    const item = DIAL.find((d) => d.digit === digit);
    if (!item) return;
    audio();
    P.state = "auto"; P.item = item; P.angle = 0; P.stopped = false; P.step = 0; P.pulses = 0;
  }

  const target = wrapper.closest("button") || wrapper;
  const holeAt = (e) => { setNdc(e); ray.setFromCamera(ndc, camera); return ray.intersectObjects(holeTargets, false)[0]; };
  const handsetAt = () => ray.intersectObjects(handset.children, true).length > 0;
  const cursor = (c) => { target.style.cursor = c; };

  target.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || P.state !== "idle") return;
    audio();
    const h = holeAt(e);
    if (h) {
      const start = pointerAngle();
      if (start === null) return;
      Object.assign(P, { state: "dragging", item: h.object.userData.item, angle: 0, lastPtr: start, maxReached: 0, stopped: false, step: 0 });
      cursor("grabbing");
    } else if (handsetAt()) {
      setOffHook(!offHook, true);
      handlers.handset?.(offHook);
    }
  });

  window.addEventListener("pointermove", (e) => {
    if (P.state === "dragging" && P.item) {
      setNdc(e);
      const a = pointerAngle();
      if (a === null) return;
      const delta = wrap(a - P.lastPtr);
      P.lastPtr = a;
      P.angle = THREE.MathUtils.clamp(P.angle - delta, 0, P.item.maxTravelRad);
      P.maxReached = Math.max(P.maxReached, P.angle);
      const st = Math.floor(P.angle / .24);
      if (st > P.step) { P.step = st; tick(1 + st * .02); }
      if (!P.stopped && P.angle >= P.item.maxTravelRad - .02) { P.stopped = true; clack(); }
      return;
    }
    if (P.state === "idle" && e.target === target) {
      const over = !!holeAt(e) || handsetAt();
      if (over !== hover) { hover = over; cursor(over ? "grab" : "pointer"); }
    }
  });

  const drop = () => {
    if (P.state !== "dragging") return;
    cursor(hover ? "grab" : "pointer");
    if (P.maxReached < .08 && P.item) { const d = P.item.digit; P.state = "idle"; autoDial(d); }
    else release();
  };
  window.addEventListener("pointerup", drop);
  window.addEventListener("pointercancel", drop);
  target.addEventListener("click", (e) => {
    if (e.detail !== 0) return; // keyboard activation only
    setOffHook(!offHook, true);
    handlers.handset?.(offHook);
  });
  cursor("pointer");

  let handsetPrev = -1, last = performance.now();
  renderer.setAnimationLoop((now) => {
    const dt = Math.min((now - last) / 1000, .05);
    last = now;

    if (P.state === "auto" && P.item) {
      const max = P.item.maxTravelRad;
      P.angle = Math.min(max, P.angle + 5.6 * dt);
      const st = Math.floor(P.angle / .24);
      if (st > P.step) { P.step = st; tick(1 + st * .02); }
      if (P.angle >= max - .005) { P.angle = max; clack(); release(); }
    }

    if (P.state === "returning") {
      const target = Math.min(4.85, P.angle * 14 + 1.1);
      P.vel += (target - P.vel) * Math.min(1, 38 * dt);
      P.angle = Math.max(0, P.angle - P.vel * dt);
      if (P.item && P.expected > 0) {
        const stepA = P.item.maxTravelRad / P.item.pulses;
        const returned = Math.max(0, P.expected * stepA - P.angle);
        const passed = Math.min(P.expected, Math.floor((returned + stepA * .25) / stepA));
        while (P.pulses < passed) { P.pulses++; relay(P.pulses); }
      }
      if (P.angle <= .002) {
        P.angle = 0; P.vel = 0;
        const done = P.item, n = P.expected;
        P.state = "idle"; P.item = null; P.expected = 0;
        if (done && n > 0) { tick(.85); handlers.dialed?.(done.digit); }
      }
    }
    wheel.rotation.z = -P.angle;

    const goal = offHook ? 1 : 0;
    if (Math.abs(handsetP - goal) > .001) handsetP += (goal - handsetP) * Math.min(1, 9.5 * dt);
    else handsetP = goal;
    if (handsetP !== handsetPrev) {
      handsetPrev = handsetP;
      const e = handsetP * handsetP * (3 - 2 * handsetP);
      handset.position.lerpVectors(restPos, liftPos, e);
      handset.rotation.set(
        THREE.MathUtils.lerp(restRot.x, liftRot.x, e),
        THREE.MathUtils.lerp(restRot.y, liftRot.y, e),
        THREE.MathUtils.lerp(restRot.z, liftRot.z, e));
      plungers.forEach((p) => { p.position.y = THREE.MathUtils.lerp(1.33, 1.44, e); });
      rebuildCord();
    }
    renderer.render(scene, camera);
  });

  return {
    lift(on) { setOffHook(Boolean(on), true); },
    dial() {}, tilt() {}, // kept for compatibility; the dial is driven by real pointer physics now
  };
}
