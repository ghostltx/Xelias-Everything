import * as THREE from "three";
import { OrbitControls } from "/OrbitControls.js";
import { RoomEnvironment } from "/RoomEnvironment.js";

export function createModelViewer(container, data) {
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(38, 1, 0.01, 10000);
  camera.up.set(0, 0, 1);
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  const room = new RoomEnvironment();
  const pmrem = new THREE.PMREMGenerator(renderer);
  const environment = pmrem.fromScene(room, 0.04);
  scene.environment = environment.texture;
  scene.environmentIntensity = 0.8;
  room.dispose();
  pmrem.dispose();
  container.prepend(renderer.domElement);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.autoRotateSpeed = .75;
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(data.positions, 3));
  geometry.setIndex(data.indices);
  geometry.computeVertexNormals();
  geometry.computeBoundingBox();
  const center = geometry.boundingBox.getCenter(new THREE.Vector3());
  const dimensions = geometry.boundingBox.getSize(new THREE.Vector3());
  const radius = Math.max(dimensions.length() / 2, .001);
  const material = new THREE.MeshStandardMaterial({ color: 0xc5cdc9, roughness: .82, metalness: .03, side: THREE.DoubleSide });
  const mesh = new THREE.Mesh(geometry, material);
  mesh.position.sub(center);
  mesh.castShadow = true;
  mesh.receiveShadow = true;
  scene.add(mesh);
  scene.add(new THREE.HemisphereLight(0xe8f1ff, 0x44484a, 1.1));
  const floorLevel = -dimensions.z / 2 - radius * .008;
  const footprint = Math.max(Math.hypot(dimensions.x, dimensions.y) / 2, radius * .36);
  const ringRadius = footprint * 1.23;
  const floor = new THREE.Mesh(
    new THREE.PlaneGeometry(radius * 5, radius * 5),
    new THREE.ShadowMaterial({ opacity: .35 })
  );
  floor.position.z = floorLevel;
  floor.receiveShadow = true;
  scene.add(floor);

  const ring = new THREE.Mesh(
    new THREE.RingGeometry(ringRadius * .988, ringRadius, 96),
    new THREE.MeshBasicMaterial({ vertexColors: true, transparent: true, opacity: .88, toneMapped: false, depthWrite: false })
  );
  const ringVertices = ring.geometry.getAttribute("position");
  const ringColors = new Float32Array(ringVertices.count * 3);
  const violet = new THREE.Color("#bdcffa");
  const blue = new THREE.Color("#8cceef");
  const tint = new THREE.Color();
  for (let i = 0; i < ringVertices.count; i++) {
    tint.copy(violet).lerp(blue, (ringVertices.getX(i) / ringRadius + 1) / 2);
    tint.toArray(ringColors, i * 3);
  }
  ring.geometry.setAttribute("color", new THREE.BufferAttribute(ringColors, 3));
  ring.position.z = floorLevel + radius * .002;
  scene.add(ring);

  const violetRim = new THREE.DirectionalLight(0xbac5eb, .65);
  violetRim.position.set(-radius * 3, radius * 2, radius * 1.6);
  scene.add(violetRim);
  const blueRim = new THREE.DirectionalLight(0x9dcbff, .85);
  blueRim.position.set(radius * 3, radius * 3, radius * 2);
  scene.add(blueRim);
  const sun = new THREE.DirectionalLight(0xffe8bb, 1.7);
  sun.position.set(radius * 2, -radius * 3, radius * 5);
  sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  sun.shadow.camera.left = sun.shadow.camera.bottom = -radius * 1.4;
  sun.shadow.camera.right = sun.shadow.camera.top = radius * 1.4;
  sun.shadow.camera.near = radius * .01;
  sun.shadow.camera.far = radius * 12;
  sun.shadow.normalBias = radius * .0003;
  sun.shadow.bias = -.0001;
  scene.add(sun);
  controls.target.set(0, 0, 0);
  function fit() {
    const aspect = Math.max(container.clientWidth / Math.max(container.clientHeight, 1), .1);
    const distance = radius / Math.sin(THREE.MathUtils.degToRad(camera.fov / 2)) * Math.max(1, 1 / aspect) * 1.2;
    camera.position.set(distance * .65, -distance * .75, distance * .6);
    camera.near = Math.max(radius / 10000, .00001);
    camera.far = Math.max(distance * 20, 100);
    camera.updateProjectionMatrix();
    controls.minDistance = radius * .02;
    controls.maxDistance = distance * 10;
    controls.update();
  }
  function resize() {
    const width = container.clientWidth, height = container.clientHeight;
    if (!width || !height) return;
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    renderer.setSize(width, height, false);
  }
  const observer = new ResizeObserver(resize);
  observer.observe(container);
  resize();
  fit();
  let frame;
  function draw() {
    controls.update();
    renderer.render(scene, camera);
    frame = requestAnimationFrame(draw);
  }
  draw();
  return {
    fit,
    setRotation(enabled) {
      controls.autoRotate = enabled;
    },
    setSun(enabled, strength) {
      sun.intensity = enabled ? strength : 0;
    },
    setMaterial(preset, color) {
      const presets = {
        matte: { roughness: .82, metalness: .03 },
        metal: { roughness: .3, metalness: .85 },
        plastic: { roughness: .34, metalness: .03 },
        ceramic: { roughness: .17, metalness: .02 }
      };
      const selected = presets[preset] || presets.matte;
      material.roughness = selected.roughness;
      material.metalness = selected.metalness;
      material.color.set(color);
    },
    dispose() {
      cancelAnimationFrame(frame);
      observer.disconnect();
      controls.dispose();
      geometry.dispose();
      material.dispose();
      floor.geometry.dispose();
      floor.material.dispose();
      ring.geometry.dispose();
      ring.material.dispose();
      sun.shadow.dispose();
      environment.dispose();
      renderer.dispose();
      renderer.domElement.remove();
    }
  };
}
