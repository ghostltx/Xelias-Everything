import * as THREE from "three";
import { OrbitControls } from "/OrbitControls.js";

export function createModelViewer(container, data) {
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x1c1e22);
  const camera = new THREE.PerspectiveCamera(38, 1, 0.01, 10000);
  camera.up.set(0, 0, 1);
  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  container.prepend(renderer.domElement);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(data.positions, 3));
  geometry.setIndex(data.indices);
  geometry.computeVertexNormals();
  geometry.computeBoundingBox();
  const center = geometry.boundingBox.getCenter(new THREE.Vector3());
  const dimensions = geometry.boundingBox.getSize(new THREE.Vector3());
  const radius = Math.max(dimensions.length() / 2, .001);
  const material = new THREE.MeshStandardMaterial({ color: 0xb7c4bc, roughness: .75, metalness: .08, side: THREE.DoubleSide });
  const mesh = new THREE.Mesh(geometry, material);
  mesh.position.sub(center);
  scene.add(mesh);
  scene.add(new THREE.HemisphereLight(0xf1fff6, 0x35413e, 2.1));
  const light = new THREE.DirectionalLight(0xffffff, 2.2);
  light.position.set(2, -3, 5);
  scene.add(light);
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
    dispose() {
      cancelAnimationFrame(frame);
      observer.disconnect();
      controls.dispose();
      geometry.dispose();
      material.dispose();
      renderer.dispose();
      renderer.domElement.remove();
    }
  };
}
