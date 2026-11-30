import {Component, useEffect, useMemo, useRef} from 'react';
import type {ReactNode} from 'react';
import {animate, motion, useMotionValue, useSpring, useTransform} from 'framer-motion';
import {Canvas, useFrame, useThree} from '@react-three/fiber';
import * as THREE from 'three';
import {OrbitControls} from 'three/addons/controls/OrbitControls.js';

class VisualFallback extends Component<{children: ReactNode}, {failed: boolean}> {
  state = {failed: false};
  static getDerivedStateFromError() { return {failed: true}; }
  render() {
    return this.state.failed ? <p className="muted" role="status">3D graphics are unavailable in this browser. The rest of Mission Control is still available.</p> : this.props.children;
  }
}

/* ---------------------------------------------------------------- smooth cursor */
export function Cursor() {
  const x = useMotionValue(-100), y = useMotionValue(-100);
  const rx = useSpring(x, {stiffness: 420, damping: 34, mass: .5});
  const ry = useSpring(y, {stiffness: 420, damping: 34, mass: .5});
  const scale = useSpring(1, {stiffness: 300, damping: 22});
  useEffect(() => {
    const move = (e: PointerEvent) => {
      x.set(e.clientX); y.set(e.clientY);
      const t = e.target as HTMLElement | null;
      scale.set(t && t.closest('button,a,[data-hover]') ? 1.9 : 1);
    };
    window.addEventListener('pointermove', move);
    return () => window.removeEventListener('pointermove', move);
  }, [x, y, scale]);
  return <>
    <motion.div className="cur-ring" style={{x: rx, y: ry, scale}}/>
    <motion.div className="cur-dot" style={{x, y}}/>
  </>;
}

/* ---------------------------------------------------------------- animated number */
export function Num({value, format}: {value: number | null | undefined; format: (v: number) => string}) {
  const ref = useRef<HTMLSpanElement>(null);
  const prev = useRef(0);
  useEffect(() => {
    if (typeof value !== 'number' || !ref.current) return;
    const c = animate(prev.current, value, {duration: 1.1, ease: [.2, .8, .2, 1],
      onUpdate: v => { if (ref.current) ref.current.textContent = format(v); }});
    prev.current = value;
    return () => c.stop();
  }, [value, format]);
  return <span ref={ref}>{typeof value === 'number' ? format(value) : '—'}</span>;
}

/* ---------------------------------------------------------------- risk dial */
export function RiskDial({risk, threshold = .1, after}: {risk: number | null | undefined; threshold?: number; after?: number | null}) {
  const r = 78, c = 2 * Math.PI * r, arc = .75;                       // 270° gauge
  const mv = useMotionValue(0);
  const spring = useSpring(mv, {stiffness: 60, damping: 18});
  useEffect(() => { mv.set(Math.min(1, typeof (after ?? risk) === 'number' ? (after ?? risk) as number : 0)); }, [risk, after, mv]);
  const dash = useTransform(spring, v => `${Math.max(.002, v) * c * arc} ${c}`);
  const shown = typeof after === 'number' ? after : risk;
  const hot = typeof shown === 'number' && shown > threshold;
  const color = hot ? '#ff6b3d' : '#c6f45e';
  const at = (t: number, rad: number) => { const a = (135 + 270 * t) * Math.PI / 180; return [110 + rad * Math.cos(a), 110 + rad * Math.sin(a)]; };
  const lim = Math.min(threshold, 1);
  const [lx1, ly1] = at(lim, 85), [lx2, ly2] = at(lim, 96), [tx, ty] = at(lim, 106);
  const knobX = useTransform(spring, v => at(Math.min(1, Math.max(0, v)), r)[0]);
  const knobY = useTransform(spring, v => at(Math.min(1, Math.max(0, v)), r)[1]);
  return <div style={{position: 'relative', width: 220, height: 220, margin: '0 auto'}}>
    <svg viewBox="0 0 220 220" width={220} height={220} style={{overflow: 'visible'}}>
      <defs><filter id="g"><feGaussianBlur stdDeviation="4"/></filter></defs>
      <circle cx="110" cy="110" r={r} fill="none" stroke="rgba(255,255,255,.07)" strokeWidth="10"
        strokeDasharray={`${c * arc} ${c}`} transform="rotate(135 110 110)" strokeLinecap="round"/>
      <motion.circle cx="110" cy="110" r={r} fill="none" stroke={color} strokeWidth="10" strokeLinecap="round"
        style={{strokeDasharray: dash}} transform="rotate(135 110 110)" filter="url(#g)" opacity={.55}/>
      <motion.circle cx="110" cy="110" r={r} fill="none" stroke={color} strokeWidth="10" strokeLinecap="round"
        style={{strokeDasharray: dash}} transform="rotate(135 110 110)"/>
      {/* the owner's limit: a notch outside the ring, labelled */}
      <line x1={lx1} y1={ly1} x2={lx2} y2={ly2} stroke="rgba(236,235,230,.75)" strokeWidth="2" strokeLinecap="round"/>
      <text x={tx} y={ty} fill="rgba(236,235,230,.6)" fontSize="9" fontFamily="JetBrains Mono, monospace"
        textAnchor={tx < 110 ? 'end' : 'start'} dominantBaseline="middle">{Math.round(threshold * 100)}% limit</text>
      {/* where the risk actually is */}
      <motion.circle r="7.5" fill={color} style={{cx: knobX, cy: knobY}} filter="url(#g)" opacity={.8}/>
      <motion.circle r="5" fill="#0b0d10" stroke={color} strokeWidth="2.5" style={{cx: knobX, cy: knobY}}/>
    </svg>
    <div style={{position: 'absolute', inset: 0, display: 'grid', placeItems: 'center', textAlign: 'center'}}>
      <div>
        <div className="big" style={{color}}><Num value={shown} format={v => `${(v * 100).toFixed(1)}%`}/></div>
        <div className="eyebrow" style={{marginTop: 8, fontSize: 9, letterSpacing: '.06em', whiteSpace: 'nowrap'}}>chance of running out</div>
        <div className="mono faint" style={{marginTop: 3, fontSize: 10.5}}>next 91 days</div>
      </div>
    </div>
  </div>;
}

/* ---------------------------------------------------------------- 2D futures fan */
export function Fan({f, after, height = 230}: {f: any; after?: any; height?: number}) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const cv = ref.current; if (!cv || !f) return;
    const dpr = window.devicePixelRatio || 1, W = cv.clientWidth, H = height;
    cv.width = W * dpr; cv.height = H * dpr;
    const g = cv.getContext('2d')!; g.scale(dpr, dpr); g.clearRect(0, 0, W, H);
    const src = after || f;
    const all = [...f.daily.map((d: any) => d.p5), ...f.daily.map((d: any) => d.p95), ...(after ? after.daily.map((d: any) => d.p5) : []), 0];
    const lo = Math.min(...all), hi = Math.max(...f.daily.map((d: any) => d.p95), ...(after ? after.daily.map((d: any) => d.p95) : []));
    const n = src.daily.length;
    const X = (i: number) => 8 + (W - 16) * i / (n - 1);
    const Y = (v: number) => 10 + (H - 24) * (1 - (v - lo) / (hi - lo || 1));
    for (const gap of src.gaps || []) {                                     // red wash on gap days
      g.fillStyle = 'rgba(255,107,61,.09)';
      g.fillRect(X(gap.start_day - 1), 0, X(gap.end_day - 1) - X(gap.start_day - 1) + 4, H);
    }
    const band = (a: string, b: string, col: string) => {
      g.beginPath(); src.daily.forEach((d: any, i: number) => g.lineTo(X(i), Y(d[a])));
      [...src.daily].reverse().forEach((d: any, i: number) => g.lineTo(X(n - 1 - i), Y(d[b])));
      g.closePath(); g.fillStyle = col; g.fill();
    };
    g.lineWidth = 1;
    for (const p of (src.paths || []).slice(0, 90)) {                     // real sampled futures
      g.beginPath(); p.forEach((v: number, i: number) => i ? g.lineTo(X(i), Y(v)) : g.moveTo(X(i), Y(v)));
      g.strokeStyle = Math.min(...p) < 0 ? 'rgba(255,107,61,.16)' : 'rgba(110,231,249,.08)'; g.stroke();
    }
    band('p5', 'p95', 'rgba(110,231,249,.07)'); band('p25', 'p75', 'rgba(110,231,249,.14)');
    g.beginPath(); src.daily.forEach((d: any, i: number) => i ? g.lineTo(X(i), Y(d.p50)) : g.moveTo(X(i), Y(d.p50)));
    g.strokeStyle = after ? '#c6f45e' : '#6ee7f9'; g.lineWidth = 2; g.stroke();
    if (after) {                                                            // ghost of the before-median
      g.beginPath(); f.daily.forEach((d: any, i: number) => i ? g.lineTo(X(i), Y(d.p50)) : g.moveTo(X(i), Y(d.p50)));
      g.setLineDash([4, 4]); g.strokeStyle = 'rgba(255,255,255,.35)'; g.lineWidth = 1; g.stroke(); g.setLineDash([]);
    }
    g.strokeStyle = 'rgba(255,107,61,.8)'; g.lineWidth = 1; g.beginPath(); g.moveTo(0, Y(0)); g.lineTo(W, Y(0)); g.stroke();
    g.fillStyle = 'rgba(255,107,61,.9)'; g.font = '10px JetBrains Mono'; g.fillText('$0', 10, Y(0) - 5);
  }, [f, after, height]);
  return <canvas ref={ref} style={{width: '100%', height, display: 'block'}}/>;
}

/* ---------------------------------------------------------------- 3D future cloud */
function CloudLine({points, color, opacity}: {points: THREE.Vector3[]; color: string; opacity: number}) {
  const line = useMemo(() => new THREE.Line(
    new THREE.BufferGeometry().setFromPoints(points),
    new THREE.LineBasicMaterial({color, opacity, transparent: true}),
  ), [points, color, opacity]);
  useEffect(() => () => {
    line.geometry.dispose();
    line.material.dispose();
  }, [line]);
  return <primitive object={line}/>;
}

function CloudControls() {
  const {camera, gl} = useThree();
  const controls = useRef<OrbitControls | null>(null);
  useEffect(() => {
    const orbit = new OrbitControls(camera, gl.domElement);
    orbit.enableZoom = false;
    orbit.enablePan = false;
    orbit.enableDamping = true;
    orbit.minPolarAngle = .9;
    orbit.maxPolarAngle = 1.6;
    orbit.minAzimuthAngle = -.9;
    orbit.maxAzimuthAngle = .9;
    orbit.update();
    controls.current = orbit;
    return () => {
      controls.current = null;
      orbit.dispose();
    };
  }, [camera, gl]);
  useFrame(() => { controls.current?.update(); });
  return null;
}

function Paths({f, after}: {f: any; after?: any}) {
  const group = useRef<THREE.Group>(null);
  const src = after || f;
  const {lines, zeroY, border} = useMemo(() => {
    const paths: number[][] = src?.paths || [];
    const all = paths.flat();
    const lo = Math.min(0, ...all), hi = Math.max(...all, 1);
    const sy = (v: number) => ((v - lo) / (hi - lo) - .5) * 4.2;
    const lines = paths.slice(0, 140).map((p, k) => {
      const z = (k / Math.max(1, paths.length - 1) - .5) * 3.2;
      const pts = p.map((v, i) => new THREE.Vector3((i / (p.length - 1) - .5) * 9, sy(v), z));
      return {pts, bad: Math.min(...p) < 0};
    });
    const zeroY = sy(0);
    const border = [[-5, -2], [5, -2], [5, 2], [-5, 2], [-5, -2]]
      .map(([x, z]) => new THREE.Vector3(x, zeroY, z));
    return {lines, zeroY, border};
  }, [src]);
  useFrame((_, dt) => { if (group.current) group.current.rotation.y += dt * .06; });
  return <group ref={group}>
    {lines.map((l, i) => <CloudLine key={i} points={l.pts}
      color={l.bad ? '#ff6b3d' : (after ? '#c6f45e' : '#6ee7f9')} opacity={l.bad ? .55 : .22}/>)}
    <mesh position={[0, zeroY, 0]} rotation={[-Math.PI / 2, 0, 0]}>
      <planeGeometry args={[10, 4]}/>
      <meshBasicMaterial color="#ff6b3d" transparent opacity={.08} side={THREE.DoubleSide}/>
    </mesh>
    <CloudLine points={border} color="#ff6b3d" opacity={.6}/>
  </group>;
}
export function FutureCloud({f, after, height = 380}: {f: any; after?: any; height?: number}) {
  if (!f?.paths?.length) return null;
  return <div style={{height, borderRadius: 16, overflow: 'hidden'}}>
    <VisualFallback><Canvas fallback={<p className="muted">3D graphics are unavailable in this browser.</p>} camera={{position: [0, 2.2, 8.5], fov: 42}} dpr={[1, 2]}>
      <fog attach="fog" args={['#07080a', 7, 16]}/>
      <Paths f={f} after={after}/>
      <CloudControls/>
    </Canvas></VisualFallback>
  </div>;
}

/* ---------------------------------------------------------------- agent core */
const CORE: Record<string, {color: string; speed: number; amp: number}> = {
  idle: {color: '#6ee7f9', speed: .3, amp: .02}, thinking: {color: '#a78bfa', speed: 1.6, amp: .09},
  tool: {color: '#c6f45e', speed: 2.4, amp: .12}, simulating: {color: '#6ee7f9', speed: 3, amp: .1},
  reading: {color: '#6ee7f9', speed: 1.2, amp: .06}, arrival: {color: '#ffc24b', speed: 1.4, amp: .07},
  waiting: {color: '#ffc24b', speed: .5, amp: .03}, working: {color: '#c6f45e', speed: 1, amp: .05},
  done: {color: '#c6f45e', speed: .4, amp: .02}, killed: {color: '#ff6b3d', speed: 0, amp: 0}, failed: {color: '#ff6b3d', speed: .2, amp: .01},
};
function Orb({phase}: {phase: string}) {
  const shell = useRef<THREE.Mesh>(null), core = useRef<THREE.Mesh>(null), ring = useRef<THREE.Mesh>(null);
  const s = CORE[phase] || CORE.idle;
  const col = useMemo(() => new THREE.Color(s.color), [s.color]);
  useFrame(({clock}, dt) => {
    const t = clock.elapsedTime;
    if (shell.current) { shell.current.rotation.y += dt * (.2 + s.speed * .4); shell.current.rotation.x += dt * .07;
      const k = 1 + Math.sin(t * (2 + s.speed * 2)) * s.amp; shell.current.scale.setScalar(k); }
    if (core.current) { const k = .55 + Math.sin(t * (1.5 + s.speed * 3)) * s.amp * 1.5; core.current.scale.setScalar(k); }
    if (ring.current) { ring.current.rotation.z += dt * (s.speed * .8 + .1); ring.current.rotation.x = 1.2 + Math.sin(t * .5) * .2; }
    [shell, core, ring].forEach(r => { const m = r.current?.material as THREE.MeshBasicMaterial | undefined; if (m) m.color.lerp(col, .06); });
  });
  return <group>
    <mesh ref={shell}><icosahedronGeometry args={[1.25, 1]}/><meshBasicMaterial color={s.color} wireframe transparent opacity={.55}/></mesh>
    <mesh ref={core}><sphereGeometry args={[1, 32, 32]}/><meshBasicMaterial color={s.color} transparent opacity={.85}/></mesh>
    <mesh ref={ring}><torusGeometry args={[1.85, .012, 8, 120]}/><meshBasicMaterial color={s.color} transparent opacity={.6}/></mesh>
  </group>;
}
export function AgentCore({phase, height = 220}: {phase: string; height?: number}) {
  return <div style={{height, position: 'relative'}}>
    <div style={{position: 'absolute', inset: '15%', borderRadius: '50%', filter: 'blur(40px)', opacity: .35,
      background: (CORE[phase] || CORE.idle).color, transition: 'background .8s'}}/>
    <VisualFallback><Canvas fallback={<p className="muted">3D graphics are unavailable in this browser.</p>} camera={{position: [0, 0, 5.2], fov: 45}} dpr={[1, 2]}><Orb phase={phase}/></Canvas></VisualFallback>
  </div>;
}
