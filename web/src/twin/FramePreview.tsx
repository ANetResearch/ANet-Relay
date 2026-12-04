// 15 §8: a small turntable of one airframe model (GLB in millimetres, GET /library/frames/{id}/model). Plain
// three.js: one canvas, one model, disposed with the component. Loaded lazily so the loader stays out of the
// main bundle.
import * as React from 'react'
import * as THREE from 'three'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'

type Vec = [number, number, number]

/** Rotation taking the model's own up and front to the view's +Y and -Z. */
export function uprightMatrix(up: Vec | null, front: Vec | null): THREE.Matrix4 {
  const u = new THREE.Vector3(...(up ?? [0, 1, 0])).normalize()
  const f = new THREE.Vector3(...(front ?? [0, 0, -1]))
  f.addScaledVector(u, -f.dot(u))
  if (f.lengthSq() < 1e-9 || u.lengthSq() < 1e-9) return new THREE.Matrix4()
  f.normalize()
  const right = new THREE.Vector3().crossVectors(f, u)
  // columns are the model axes seen from the view; the inverse (transpose) turns the model upright
  return new THREE.Matrix4().makeBasis(right, u, f.clone().negate()).transpose()
}

export default function FramePreview({ url, up, front, label }: { url: string; up: Vec | null; front: Vec | null; label: string }) {
  const host = React.useRef<HTMLDivElement>(null)
  const [state, setState] = React.useState<'loading' | 'ready' | 'failed'>('loading')
  const upKey = JSON.stringify(up)
  const frontKey = JSON.stringify(front)
  React.useEffect(() => {
    const el = host.current
    if (!el) return
    let renderer: THREE.WebGLRenderer
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true })
    } catch {
      queueMicrotask(() => setState('failed'))
      return
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    el.appendChild(renderer.domElement)
    const scene = new THREE.Scene()
    const camera = new THREE.PerspectiveCamera(32, 1, 0.01, 100)
    scene.add(new THREE.HemisphereLight(0xffffff, 0x30343c, 1.6))
    const key = new THREE.DirectionalLight(0xffffff, 2.2)
    key.position.set(2, 3, 2)
    scene.add(key)
    const turn = new THREE.Group()
    scene.add(turn)
    const material = new THREE.MeshStandardMaterial({ color: 0x8b93a1, metalness: 0.35, roughness: 0.55 })
    const geometries: THREE.BufferGeometry[] = []
    let alive = true
    let raf = 0
    const still = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false
    const size = () => {
      const w = el.clientWidth || 240
      const h = el.clientHeight || 150
      renderer.setSize(w, h, false)
      camera.aspect = w / h
      camera.updateProjectionMatrix()
    }
    const draw = () => renderer.render(scene, camera)
    const spin = (now: number) => {
      turn.rotation.y = now / 4000
      draw()
      raf = requestAnimationFrame(spin)
    }
    const observer = new ResizeObserver(() => {
      size()
      draw()
    })
    observer.observe(el)
    size()
    new GLTFLoader().load(
      url,
      (gltf) => {
        if (!alive) return
        const model = gltf.scene
        model.applyMatrix4(uprightMatrix(JSON.parse(upKey) as Vec | null, JSON.parse(frontKey) as Vec | null))
        model.updateMatrixWorld(true)
        const box = new THREE.Box3().setFromObject(model)
        const centre = box.getCenter(new THREE.Vector3())
        const radius = box.getSize(new THREE.Vector3()).length() / 2 || 1
        model.position.sub(centre)
        model.traverse((o) => {
          const mesh = o as THREE.Mesh
          if (!mesh.isMesh) return
          geometries.push(mesh.geometry)
          mesh.material = material
        })
        turn.scale.setScalar(1 / radius)
        turn.add(model)
        camera.position.set(0, 1.5, 2.9)
        camera.lookAt(0, 0, 0)
        turn.rotation.y = 0.6
        setState('ready')
        if (still) draw()
        else raf = requestAnimationFrame(spin)
      },
      undefined,
      () => alive && setState('failed'),
    )
    return () => {
      alive = false
      cancelAnimationFrame(raf)
      observer.disconnect()
      geometries.forEach((g) => g.dispose())
      material.dispose()
      renderer.dispose()
      renderer.domElement.remove()
    }
  }, [url, upKey, frontKey])
  return <div ref={host} role="img" aria-label={label} className="h-[150px] w-full overflow-hidden rounded-sm bg-muted [&>canvas]:block [&>canvas]:size-full" data-frame-preview={state} />
}
