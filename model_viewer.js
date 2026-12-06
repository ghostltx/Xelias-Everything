import * as THREE from "three";
import { OrbitControls } from "/OrbitControls.js";
import { RoomEnvironment } from "/RoomEnvironment.js";

const materials = {
  metal: { roughness: .3, metalness: .88, clearcoat: 0, transmission: 0 },
  wood: { roughness: .57, metalness: 0, clearcoat: .07, coatRoughness: .35, transmission: 0 },
  ceramic: { roughness: .12, metalness: 0, clearcoat: 1, coatRoughness: .055, environment: 1.18, transmission: 0 },
  plastic: { roughness: .19, metalness: 0, clearcoat: .52, coatRoughness: .12, transmission: 0 },
  glass: { roughness: .025, metalness: 0, clearcoat: 0, transmission: 1 }
};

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
  // The transmission pass samples the rendered scene, including this grid.
  const backdrop = document.createElement("canvas");
  const backdropContext = backdrop.getContext("2d");
  const refractionGrid = new THREE.CanvasTexture(backdrop);
  refractionGrid.colorSpace = THREE.SRGBColorSpace;
  refractionGrid.generateMipmaps = false;
  refractionGrid.minFilter = THREE.LinearFilter;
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
  const material = new THREE.MeshPhysicalMaterial({
    roughness: materials.plastic.roughness,
    clearcoat: materials.plastic.clearcoat,
    clearcoatRoughness: materials.plastic.coatRoughness,
    color: 0x6384a9,
    side: THREE.DoubleSide,
    ior: 1.46,
    thickness: radius * .12
  });
  const grainStrength = { value: 0 };
  material.onBeforeCompile = (shader) => {
    shader.uniforms.grainStrength = grainStrength;
    shader.uniforms.grainCenter = { value: center };
    shader.uniforms.grainScale = { value: 1 / radius };
    shader.vertexShader = shader.vertexShader.replace("#include <common>", `
      #include <common>
      varying vec3 grainPosition;
      uniform vec3 grainCenter;
      uniform float grainScale;
    `).replace("#include <begin_vertex>", `
      #include <begin_vertex>
      grainPosition = (position - grainCenter) * grainScale;
    `);
    shader.fragmentShader = shader.fragmentShader.replace("#include <common>", `
      #include <common>
      varying vec3 grainPosition;
      uniform float grainStrength;

      float woodHash(vec2 cell) {
        vec3 p = fract(vec3(cell.xyx) * 0.1031);
        p += dot(p, p.yzx + 33.33);
        return fract((p.x + p.y) * p.z);
      }

      float woodNoise(vec2 point) {
        vec2 cell = floor(point);
        vec2 f = fract(point);
        f = f * f * (3.0 - 2.0 * f);
        return mix(
          mix(woodHash(cell), woodHash(cell + vec2(1.0, 0.0)), f.x),
          mix(woodHash(cell + vec2(0.0, 1.0)), woodHash(cell + 1.0), f.x),
          f.y
        );
      }
    `).replace("#include <color_fragment>", `
      #include <color_fragment>
      if (grainStrength > 0.0) {
        vec3 p = grainPosition;
        float bend = woodNoise(vec2(p.y * 3.0, p.z * 2.2)) - 0.5;
        vec2 crossSection = p.xy + vec2(0.38 + bend * 0.19, -0.17 + bend * 0.1);
        float rings = length(crossSection * vec2(1.0, 1.42)) * 23.0;
        rings += woodNoise(vec2(rings * 0.19, p.z * 2.7)) * 0.76;
        float latewood = smoothstep(0.7, 0.99, fract(rings));
        float fibers = woodNoise(vec2((p.x + p.y * 0.47) * 128.0, p.z * 7.0));
        float pores = smoothstep(0.73, 0.97, woodNoise(vec2(p.y * 160.0, p.z * 27.0)));
        float variation = woodNoise(vec2(rings * 0.62, p.z * 3.5));
        vec3 grain = mix(vec3(0.94, 0.86, 0.76), vec3(1.12, 1.07, 0.99), variation);
        grain *= 1.0 - latewood * 0.20 + (fibers - 0.5) * 0.19 - pores * 0.13;
        diffuseColor.rgb *= mix(vec3(1.0), grain, grainStrength);
      }
    `).replace("#include <opaque_fragment>", `
      #include <opaque_fragment>
      #ifdef USE_TRANSMISSION
        float facing = clamp(abs(dot(normalize(normal), normalize(vViewPosition))), 0.0, 1.0);
        gl_FragColor.a *= mix(0.38, 0.94, pow(1.0 - facing, 2.4));
      #endif
    `);
  };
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
    backdrop.width = width;
    backdrop.height = height;
    backdropContext.fillStyle = "#f8fafc";
    backdropContext.fillRect(0, 0, width, height);
    backdropContext.fillStyle = "#0f172a1e";
    for (let x = 0; x < width; x += 28) backdropContext.fillRect(x, 0, 1, height);
    for (let y = 0; y < height; y += 28) backdropContext.fillRect(0, y, width, 1);
    refractionGrid.needsUpdate = true;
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
      const selected = materials[preset] || materials.plastic;
      const glass = selected.transmission > 0;
      material.roughness = selected.roughness;
      material.metalness = selected.metalness;
      material.clearcoatRoughness = selected.coatRoughness ?? 0;
      material.envMapIntensity = selected.environment ?? 1;
      if (material.clearcoat !== selected.clearcoat || material.transmission !== selected.transmission) {
        material.clearcoat = selected.clearcoat;
        material.transmission = selected.transmission;
        material.toneMapped = !glass;
        material.transparent = glass;
        scene.background = glass ? refractionGrid : null;
        material.needsUpdate = true;
      }
      material.color.set(color);
      grainStrength.value = preset === "wood" ? 1 : 0;
      mesh.castShadow = !glass;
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
      refractionGrid.dispose();
      renderer.dispose();
      renderer.domElement.remove();
    }
  };
}
