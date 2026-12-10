import assert from 'node:assert/strict';
import test from 'node:test';
import {
  Bone,
  BufferGeometry,
  Cache,
  Float32BufferAttribute,
  Group,
  Matrix4,
  Mesh,
  MeshBasicMaterial,
  Object3D,
  Skeleton,
  SkinnedMesh,
  Texture,
  Uint16BufferAttribute,
} from 'three';
import {
  AvatarAssetRegistry,
  AvatarRegistryError,
  AvatarRuntime,
  AvatarValidationError,
  GltfAvatarAssetLoader,
  getCompatibleFamilyKeys,
  isItemCompatibleWithFamily,
} from '../dist/index.js';

const REFS = {
  rigA: { id: 'test:rig/humanoid', version: '1.0.0' },
  rigB: { id: 'test:rig/quadruped', version: '1.0.0' },
  baseFamily: { id: 'test:family/studio-female', version: '1.0.0' },
  variantFamily: { id: 'test:family/studio-female-curvy', version: '1.0.0' },
  chainedVariantFamily: { id: 'test:family/studio-female-curvy-tall', version: '1.0.0' },
  otherFamily: { id: 'test:family/studio-male', version: '1.0.0' },
  baseBodyAsset: { id: 'test:asset/body-female', version: '1.0.0' },
  variantBodyAsset: { id: 'test:asset/body-female-curvy', version: '1.0.0' },
  otherBodyAsset: { id: 'test:asset/body-male', version: '1.0.0' },
  dressAsset: { id: 'test:asset/dress', version: '1.0.0' },
  hatAsset: { id: 'test:asset/hat', version: '1.0.0' },
  maleCoatAsset: { id: 'test:asset/male-coat', version: '1.0.0' },
  wrongRigItemAsset: { id: 'test:asset/quad-saddle', version: '1.0.0' },
  clipAsset: { id: 'test:asset/clip-idle', version: '1.0.0' },
  dressItem: { id: 'test:item/dress', version: '1.0.0' },
  hatItem: { id: 'test:item/hat', version: '1.0.0' },
  maleCoatItem: { id: 'test:item/male-coat', version: '1.0.0' },
  wrongRigItem: { id: 'test:item/quad-saddle', version: '1.0.0' },
};

function makeRig(ref) {
  return {
    ...ref,
    upAxis: '+Y',
    forwardAxis: '+Z',
    handedness: 'right',
    unitsPerMeter: 1,
    referencePose: 'A',
    rootMotionBone: 'hips',
    bones: [
      { id: 'hips', aliases: ['mixamorig:Hips'], required: true },
      { id: 'head', aliases: ['mixamorig:Head'], required: true },
    ],
  };
}

function makeFamily(ref, bodyAsset, extras = {}) {
  return {
    ...ref,
    rig: extras.rig ?? REFS.rigA,
    body: {
      asset: bodyAsset,
      meshNode: 'Body',
      regions: [
        { id: 'torso.upper', indexOffset: 0, indexCount: 3 },
        { id: 'head', indexOffset: 3, indexCount: 3 },
      ],
    },
    sockets: [{ id: 'hat', bone: 'head' }],
    ...extras,
  };
}

function createCorePack() {
  return {
    id: 'test:pack/core',
    version: '1.0.0',
    rigs: [makeRig(REFS.rigA), makeRig(REFS.rigB)],
    assets: [
      { ...REFS.baseBodyAsset, uri: '/body-female.glb', kind: 'body' },
      { ...REFS.otherBodyAsset, uri: '/body-male.glb', kind: 'body' },
      { ...REFS.dressAsset, uri: '/dress.glb', kind: 'wearable' },
      { ...REFS.hatAsset, uri: '/hat.glb', kind: 'accessory' },
      { ...REFS.maleCoatAsset, uri: '/male-coat.glb', kind: 'wearable' },
      { ...REFS.wrongRigItemAsset, uri: '/quad-saddle.glb', kind: 'wearable' },
    ],
    families: [
      makeFamily(REFS.baseFamily, REFS.baseBodyAsset),
      makeFamily(REFS.otherFamily, REFS.otherBodyAsset),
    ],
    items: [
      {
        ...REFS.dressItem,
        kind: 'wearable',
        compatibility: { families: [REFS.baseFamily], rig: REFS.rigA },
        render: { type: 'skinned', asset: REFS.dressAsset, meshNodes: ['Dress'] },
        occupies: ['outfit'],
        coversBody: ['torso.upper'],
      },
      {
        ...REFS.hatItem,
        kind: 'accessory',
        compatibility: { families: [REFS.baseFamily] },
        render: { type: 'socket', asset: REFS.hatAsset, socket: 'hat' },
        occupies: ['head.outer'],
      },
      {
        ...REFS.maleCoatItem,
        kind: 'wearable',
        compatibility: { families: [REFS.otherFamily], rig: REFS.rigA },
        render: { type: 'skinned', asset: REFS.maleCoatAsset, meshNodes: ['MaleCoat'] },
        occupies: ['upper.outer'],
      },
      {
        ...REFS.wrongRigItem,
        kind: 'wearable',
        compatibility: { families: [REFS.baseFamily], rig: REFS.rigB },
        render: { type: 'skinned', asset: REFS.wrongRigItemAsset, meshNodes: ['Saddle'] },
        occupies: ['upper.armor'],
      },
    ],
  };
}

function createSkinnedMeshGroup(meshName) {
  const root = new Group();
  const hips = new Bone();
  hips.name = 'mixamorig:Hips';
  const head = new Bone();
  head.name = 'mixamorig:Head';
  head.position.y = 1;
  hips.add(head);
  root.add(hips);
  root.updateMatrixWorld(true);

  const geometry = new BufferGeometry();
  geometry.setAttribute('position', new Float32BufferAttribute([
    0, 0, 0, 1, 0, 0, 0, 1, 0,
    0, 1, 0, 1, 1, 0, 0, 2, 0,
  ], 3));
  geometry.setIndex(new Uint16BufferAttribute([0, 1, 2, 3, 4, 5], 1));
  geometry.setAttribute('skinIndex', new Uint16BufferAttribute([
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
    1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0,
  ], 4));
  geometry.setAttribute('skinWeight', new Float32BufferAttribute([
    1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0,
    1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0,
  ], 4));

  const skeleton = new Skeleton([hips, head]);
  skeleton.calculateInverses();
  const material = new MeshBasicMaterial({ color: '#ffffff' });
  const mesh = new SkinnedMesh(geometry, material);
  mesh.name = meshName;
  root.add(mesh);
  mesh.bind(skeleton, new Matrix4());
  return root;
}

function createMockGltf(tag) {
  const scene = new Group();
  scene.name = tag;
  const geometry = new BufferGeometry();
  geometry.setAttribute('position', new Float32BufferAttribute([0, 0, 0, 1, 0, 0, 0, 1, 0], 3));
  const texture = new Texture();
  const material = new MeshBasicMaterial({ color: '#cccccc', map: texture });
  let geometryDisposed = false;
  let materialDisposed = false;
  let textureDisposed = false;
  let textureDisposeCount = 0;
  const origGeoDispose = geometry.dispose.bind(geometry);
  const origMatDispose = material.dispose.bind(material);
  const origTexDispose = texture.dispose.bind(texture);
  geometry.dispose = () => {
    geometryDisposed = true;
    origGeoDispose();
  };
  material.dispose = () => {
    materialDisposed = true;
    origMatDispose();
  };
  texture.dispose = () => {
    textureDisposed = true;
    textureDisposeCount += 1;
    origTexDispose();
  };
  const mesh = new Mesh(geometry, material);
  mesh.name = `${tag}Mesh`;
  scene.add(mesh);
  return {
    gltf: { scene, scenes: [scene], animations: [], cameras: [], asset: {}, parser: {}, userData: {} },
    isShellDisposed: () => geometryDisposed && materialDisposed,
    isTextureDisposed: () => textureDisposed,
    textureDisposeCount: () => textureDisposeCount,
    isDisposed: () => geometryDisposed && materialDisposed && textureDisposed,
  };
}

test('AvatarAssetRegistry.uninstall removes pack items, families, rigs, and assets without corrupting other packs', () => {
  const registry = new AvatarAssetRegistry();
  registry.install(createCorePack());

  const customRig = { id: 'local:rig/custom', version: '1.0.0' };
  const customBodyAsset = { id: 'local:asset/custom-body', version: '1.0.0' };
  const customFamily = { id: 'local:family/custom', version: '1.0.0' };
  const customItemAsset = { id: 'local:asset/custom-armor', version: '1.0.0' };
  const customItem = { id: 'local:item/custom-armor', version: '1.0.0' };
  const customPack = {
    id: 'local:custom/my-pack',
    version: '1.0.0',
    dependencies: [{ id: 'test:pack/core', version: '1.0.0' }],
    rigs: [makeRig(customRig)],
    assets: [
      { ...customBodyAsset, uri: 'blob:custom-body', kind: 'body' },
      { ...customItemAsset, uri: 'blob:custom-armor', kind: 'wearable' },
      { ...REFS.clipAsset, uri: 'blob:custom-idle', kind: 'animation' },
    ],
    families: [makeFamily(customFamily, customBodyAsset, { rig: customRig })],
    items: [
      {
        ...customItem,
        kind: 'wearable',
        compatibility: { families: [REFS.baseFamily, customFamily] },
        render: { type: 'skinned', asset: customItemAsset },
        occupies: ['upper.armor'],
      },
    ],
  };

  registry.install(customPack);
  assert.equal(registry.hasPack('local:custom/my-pack@1.0.0'), true);
  assert.equal(registry.hasPack('local:custom/my-pack'), true);
  assert.equal(registry.getAsset(REFS.clipAsset)?.kind, 'animation');

  // Cannot uninstall core pack while custom pack depends on it.
  assert.throws(
    () => registry.uninstall({ id: 'test:pack/core', version: '1.0.0' }),
    AvatarRegistryError,
  );
  assert.equal(registry.hasPack({ id: 'test:pack/core', version: '1.0.0' }), true);

  // Uninstall custom pack by bare id string.
  assert.equal(registry.uninstall('local:custom/my-pack'), true);
  assert.equal(registry.uninstall('local:custom/my-pack'), false);
  assert.equal(registry.hasPack('local:custom/my-pack@1.0.0'), false);
  assert.equal(registry.getRig(customRig), undefined);
  assert.equal(registry.getFamily(customFamily), undefined);
  assert.equal(registry.getItem(customItem), undefined);
  assert.equal(registry.getAsset(customItemAsset), undefined);
  assert.equal(registry.getAsset(REFS.clipAsset), undefined);

  // Core pack remains intact.
  assert.equal(registry.hasPack({ id: 'test:pack/core', version: '1.0.0' }), true);
  assert.equal(registry.requireFamily(REFS.baseFamily).id, REFS.baseFamily.id);
  assert.equal(registry.requireItem(REFS.dressItem).id, REFS.dressItem.id);

  // Re-install and uninstall by VersionedId and exact key string.
  registry.install(customPack);
  assert.equal(registry.uninstall({ id: 'local:custom/my-pack', version: '1.0.0' }), true);
  registry.install(customPack);
  assert.equal(registry.uninstall('local:custom/my-pack@1.0.0'), true);

  // Ambiguous bare id throws when multiple versions are installed.
  registry.install({ id: 'local:custom/multi', version: '1.0.0', assets: [{ id: 'a1', version: '1.0.0', uri: '/a1.glb' }] });
  registry.install({ id: 'local:custom/multi', version: '2.0.0', assets: [{ id: 'a2', version: '1.0.0', uri: '/a2.glb' }] });
  assert.throws(() => registry.uninstall('local:custom/multi'), AvatarRegistryError);
  assert.equal(registry.uninstall('local:custom/multi@2.0.0'), true);
  assert.equal(registry.uninstall('local:custom/multi'), true);
});

test('AvatarAssetRegistry.replace atomically upserts and hot-reloads packs without breaking dependents', () => {
  const registry = new AvatarAssetRegistry();
  registry.replace(createCorePack()); // upsert when not installed
  assert.equal(registry.hasPack('test:pack/core@1.0.0'), true);

  const customAssetV1 = { id: 'local:asset/cape', version: '1.0.0', uri: 'blob:cape-v1', kind: 'wearable' };
  const customItemV1 = {
    id: 'local:item/cape',
    version: '1.0.0',
    kind: 'wearable',
    compatibility: { families: [REFS.baseFamily], rig: REFS.rigA },
    render: { type: 'skinned', asset: { id: 'local:asset/cape', version: '1.0.0' } },
    occupies: ['back'],
  };
  registry.install({
    id: 'local:custom/cape-pack',
    version: '1.0.0',
    dependencies: [{ id: 'test:pack/core', version: '1.0.0' }],
    assets: [customAssetV1],
    items: [customItemV1],
  });

  // Replace custom pack with updated URI + new item, removing none needed by others.
  const customAssetV2 = { id: 'local:asset/cape', version: '1.0.0', uri: 'blob:cape-v2', kind: 'wearable' };
  const beltAsset = { id: 'local:asset/belt', version: '1.0.0', uri: 'blob:belt-v1', kind: 'wearable' };
  const beltItem = {
    id: 'local:item/belt',
    version: '1.0.0',
    kind: 'wearable',
    compatibility: { families: [REFS.baseFamily], rig: REFS.rigA },
    render: { type: 'skinned', asset: { id: 'local:asset/belt', version: '1.0.0' } },
    occupies: ['waist'],
  };
  registry.replace({
    id: 'local:custom/cape-pack',
    version: '1.0.0',
    dependencies: [{ id: 'test:pack/core', version: '1.0.0' }],
    assets: [customAssetV2, beltAsset],
    items: [customItemV1, beltItem],
  });

  assert.equal(registry.requireAsset({ id: 'local:asset/cape', version: '1.0.0' }).uri, 'blob:cape-v2');
  assert.equal(registry.requireItem({ id: 'local:item/belt', version: '1.0.0' }).occupies[0], 'waist');

  // Replacing core pack while preserving baseFamily & rigA succeeds even with dependent cape-pack.
  const updatedCore = createCorePack();
  updatedCore.assets[2] = { ...REFS.dressAsset, uri: '/dress-reexported.glb', kind: 'wearable' };
  registry.replace(updatedCore);
  assert.equal(registry.requireAsset(REFS.dressAsset).uri, '/dress-reexported.glb');
  assert.equal(registry.requireItem({ id: 'local:item/cape', version: '1.0.0' }).id, 'local:item/cape');

  // Replacing core pack removing baseFamily (referenced by cape-pack) fails atomically.
  const brokenCore = createCorePack();
  brokenCore.families = [makeFamily(REFS.otherFamily, REFS.otherBodyAsset)];
  brokenCore.items = [brokenCore.items[2]];
  assert.throws(() => registry.replace(brokenCore), AvatarRegistryError);
  // Previous state is preserved intact!
  assert.equal(registry.requireAsset(REFS.dressAsset).uri, '/dress-reexported.glb');
  assert.equal(registry.requireFamily(REFS.baseFamily).id, REFS.baseFamily.id);

  // Replacing with an invalid pack fails atomically and leaves previous pack untouched.
  assert.throws(() => registry.replace({
    id: 'local:custom/cape-pack',
    version: '1.0.0',
    items: [{ ...customItemV1, render: { type: 'skinned', asset: { id: 'missing:asset', version: '1.0.0' } } }],
  }), AvatarRegistryError);
  assert.equal(registry.requireAsset({ id: 'local:asset/cape', version: '1.0.0' }).uri, 'blob:cape-v2');
  assert.equal(registry.getItem({ id: 'local:item/belt', version: '1.0.0' })?.id, 'local:item/belt');
});

test('GltfAvatarAssetLoader.evict clears cached GLTF templates by URI, asset key, VersionedId, or all', async () => {
  const registry = new AvatarAssetRegistry();
  const assetA = { id: 'local:asset/a', version: '1.0.0' };
  const assetB = { id: 'local:asset/b', version: '1.0.0' };
  registry.install({
    id: 'local:pack/assets',
    version: '1.0.0',
    assets: [
      { ...assetA, uri: '/assets/a.glb', kind: 'wearable' },
      { ...assetB, uri: '/assets/b.glb', kind: 'wearable' },
    ],
  });

  const loader = new GltfAvatarAssetLoader(registry);
  const loadCalls = [];
  const templates = [];
  loader.loader.loadAsync = async (uri) => {
    loadCalls.push(uri);
    const created = createMockGltf(`${uri}#${loadCalls.length}`);
    templates.push({ uri, ...created });
    return created.gltf;
  };

  // Load both assets once; second load hits cache.
  const a1 = await loader.load(assetA);
  const a2 = await loader.load(assetA);
  const b1 = await loader.load(assetB);
  assert.deepEqual(loadCalls, ['/assets/a.glb', '/assets/b.glb']);
  assert.equal(a1.root.name, '/assets/a.glb#1');
  assert.equal(a2.root.name, '/assets/a.glb#1');
  a1.dispose?.();
  a2.dispose?.();
  b1.dispose?.();

  // Evict assetA by URI: template A is disposed, template B stays cached.
  Cache.enabled = true;
  Cache.add('/assets/a.glb', new ArrayBuffer(8));
  loader.evict('/assets/a.glb');
  assert.equal(templates[0].isDisposed(), true);
  assert.equal(templates[1].isDisposed(), false);
  assert.equal(Cache.get('/assets/a.glb'), undefined);
  Cache.enabled = false;

  const a3 = await loader.load(assetA);
  const b2 = await loader.load(assetB);
  assert.deepEqual(loadCalls, ['/assets/a.glb', '/assets/b.glb', '/assets/a.glb']);
  assert.equal(a3.root.name, '/assets/a.glb#3');
  assert.equal(b2.root.name, '/assets/b.glb#2');
  a3.dispose?.();
  b2.dispose?.();

  // Evict assetB by versioned asset key string.
  loader.evict('local:asset/b@1.0.0');
  assert.equal(templates[1].isDisposed(), true);
  assert.equal(templates[2].isDisposed(), false);

  const b3 = await loader.load(assetB);
  assert.equal(b3.root.name, '/assets/b.glb#4');
  b3.dispose?.();

  // Auto-evicts when registry.replace updates the URI for the same VersionedId.
  registry.replace({
    id: 'local:pack/assets',
    version: '1.0.0',
    assets: [
      { ...assetA, uri: 'blob:a-reexported', kind: 'wearable' },
      { ...assetB, uri: '/assets/b.glb', kind: 'wearable' },
    ],
  });
  const a4 = await loader.load(assetA);
  assert.equal(templates[2].isDisposed(), true);
  assert.equal(a4.root.name, 'blob:a-reexported#5');
  a4.dispose?.();

  // Evict all when called with no arguments.
  loader.evict();
  assert.equal(templates[3].isDisposed(), true);
  assert.equal(templates[4].isDisposed(), true);
});

test('GltfAvatarAssetLoader.evict keeps shared GPU textures alive until all live clones are disposed', async () => {
  const registry = new AvatarAssetRegistry();
  const assetA = { id: 'local:asset/textured', version: '1.0.0' };
  registry.install({
    id: 'local:pack/textured',
    version: '1.0.0',
    assets: [{ ...assetA, uri: '/assets/textured.glb', kind: 'wearable' }],
  });

  const loader = new GltfAvatarAssetLoader(registry);
  const templates = [];
  loader.loader.loadAsync = async (uri) => {
    const created = createMockGltf(`${uri}#${templates.length + 1}`);
    templates.push(created);
    return created.gltf;
  };

  // Load two live clones sharing the cached template texture.
  const clone1 = await loader.load(assetA);
  const clone2 = await loader.load(assetA);
  assert.equal(templates.length, 1);

  // Evict while both clones are still mounted (e.g. during hot-reload before re-equip finishes).
  loader.evict('/assets/textured.glb');
  assert.equal(templates[0].isShellDisposed(), true);
  assert.equal(templates[0].isTextureDisposed(), false);

  // Hot-reloading immediately fetches a fresh template without disturbing live clones.
  const reloaded = await loader.load(assetA);
  assert.equal(templates.length, 2);
  assert.equal(templates[0].isTextureDisposed(), false);
  assert.equal(templates[1].isTextureDisposed(), false);

  // Disposing clone1 (even twice) keeps template 0's shared texture alive while clone2 is mounted.
  clone1.dispose?.();
  clone1.dispose?.();
  assert.equal(templates[0].isTextureDisposed(), false);

  // Disposing the last live clone (clone2) disposes template 0's shared texture exactly once.
  clone2.dispose?.();
  assert.equal(templates[0].isTextureDisposed(), true);
  assert.equal(templates[0].textureDisposeCount(), 1);
  assert.equal(templates[1].isTextureDisposed(), false);

  // Test evicting an in-flight load: waiter still gets an intact texture until its clone is disposed.
  let resolveInFlight;
  const inFlightPromise = new Promise((resolve) => {
    resolveInFlight = resolve;
  });
  loader.evict(assetA);
  assert.equal(templates[1].isShellDisposed(), true);
  assert.equal(templates[1].isTextureDisposed(), false);
  reloaded.dispose?.();
  assert.equal(templates[1].isTextureDisposed(), true);

  loader.loader.loadAsync = async () => inFlightPromise;
  const pendingLoad = loader.load(assetA);
  loader.evict(assetA); // evict while load is still in-flight!

  const inFlightTemplate = createMockGltf('in-flight');
  resolveInFlight(inFlightTemplate.gltf);
  const inFlightClone = await pendingLoad;

  assert.equal(inFlightTemplate.isShellDisposed(), true);
  assert.equal(inFlightTemplate.isTextureDisposed(), false);
  inFlightClone.dispose?.();
  assert.equal(inFlightTemplate.isTextureDisposed(), true);
  assert.equal(inFlightTemplate.textureDisposeCount(), 1);
});

test('AvatarFamilyDefinition wearableFamily, baseSlug, profile validate and enable base wardrobe reuse', async () => {
  const registry = new AvatarAssetRegistry();
  registry.install(createCorePack());

  // Invalid wearableFamily / baseSlug / profile rejected cleanly.
  assert.throws(() => registry.install({
    id: 'test:pack/bad-variant',
    version: '1.0.0',
    assets: [{ ...REFS.variantBodyAsset, uri: '/curvy.glb', kind: 'body' }],
    families: [makeFamily(REFS.variantFamily, REFS.variantBodyAsset, { baseSlug: '   ' })],
  }), AvatarValidationError);

  assert.throws(() => registry.install({
    id: 'test:pack/bad-profile',
    version: '1.0.0',
    assets: [{ ...REFS.variantBodyAsset, uri: '/curvy.glb', kind: 'body' }],
    families: [makeFamily(REFS.variantFamily, REFS.variantBodyAsset, { profile: [] })],
  }), AvatarValidationError);

  // Install Type A morphed base variant + chained variant.
  const variantFamilyDef = makeFamily(REFS.variantFamily, REFS.variantBodyAsset, {
    wearableFamily: REFS.baseFamily,
    baseSlug: 'female',
    profile: { gender: 'female', chestLabel: 'Bust', variantMorph: 'BaseBodyCurvy' },
  });
  const chainedFamilyDef = makeFamily(REFS.chainedVariantFamily, REFS.variantBodyAsset, {
    wearableFamily: REFS.variantFamily,
    baseSlug: 'female',
  });
  registry.install({
    id: 'test:pack/variants',
    version: '1.0.0',
    dependencies: [{ id: 'test:pack/core', version: '1.0.0' }],
    assets: [{ ...REFS.variantBodyAsset, uri: '/body-female-curvy.glb', kind: 'body' }],
    families: [variantFamilyDef, chainedFamilyDef],
  });

  const installedVariant = registry.requireFamily(REFS.variantFamily);
  assert.deepEqual(installedVariant.wearableFamily, REFS.baseFamily);
  assert.equal(installedVariant.baseSlug, 'female');
  assert.equal(installedVariant.profile?.chestLabel, 'Bust');

  // Helper functions report exact + wearableFamily compatibility.
  assert.deepEqual(getCompatibleFamilyKeys(installedVariant), [
    'test:family/studio-female-curvy@1.0.0',
    'test:family/studio-female@1.0.0',
  ]);
  assert.equal(isItemCompatibleWithFamily(registry.requireItem(REFS.dressItem), installedVariant), true);
  assert.equal(isItemCompatibleWithFamily(registry.requireItem(REFS.hatItem), installedVariant), true);
  assert.equal(isItemCompatibleWithFamily(registry.requireItem(REFS.maleCoatItem), installedVariant), false);
  assert.equal(isItemCompatibleWithFamily(registry.requireItem(REFS.wrongRigItem), installedVariant), false);

  // Registry compatible items query resolves wearableFamily + chained wearableFamily.
  assert.deepEqual(
    registry.listCompatibleItems(REFS.variantFamily).map((item) => item.id).sort(),
    ['test:item/dress', 'test:item/hat'],
  );
  assert.deepEqual(
    registry.listCompatibleItems(REFS.chainedVariantFamily).map((item) => item.id).sort(),
    ['test:item/dress', 'test:item/hat'],
  );

  // Runtime equips base family skinned & socket wearables directly onto morphed variant body!
  const testLoader = {
    async load(ref) {
      const key = `${ref.id}@${ref.version}`;
      if (key === 'test:asset/body-female-curvy@1.0.0') return { root: createSkinnedMeshGroup('Body') };
      if (key === 'test:asset/dress@1.0.0') return { root: createSkinnedMeshGroup('Dress') };
      if (key === 'test:asset/hat@1.0.0') {
        const root = new Group();
        root.name = 'Hat';
        return { root };
      }
      if (key === 'test:asset/male-coat@1.0.0') return { root: createSkinnedMeshGroup('MaleCoat') };
      if (key === 'test:asset/quad-saddle@1.0.0') return { root: createSkinnedMeshGroup('Saddle') };
      throw new Error(`Unexpected asset ${key}`);
    },
  };

  const runtime = new AvatarRuntime(registry, testLoader);
  const variantAvatar = await runtime.create({ family: REFS.variantFamily });

  assert.equal(variantAvatar.equipment.isCompatible(REFS.dressItem), true);
  assert.equal(variantAvatar.equipment.isCompatible(REFS.hatItem), true);
  assert.equal(variantAvatar.equipment.isCompatible(REFS.maleCoatItem), false);
  assert.equal(variantAvatar.equipment.isCompatible(REFS.wrongRigItem), false);

  const dress = await variantAvatar.equipment.equip(REFS.dressItem, { instanceId: 'dress-1' });
  assert.equal(dress.root.getObjectByName('Dress').skeleton, variantAvatar.bodyMesh.skeleton);
  const hat = await variantAvatar.equipment.equip(REFS.hatItem, { instanceId: 'hat-1' });
  assert.equal(hat.root.parent, variantAvatar.sockets.require('hat'));

  // Unrelated family and mismatched rig still throw.
  await assert.rejects(() => variantAvatar.equipment.equip(REFS.maleCoatItem), /not compatible/);
  await assert.rejects(() => variantAvatar.equipment.equip(REFS.wrongRigItem), /incompatible rig/);

  variantAvatar.dispose();
});
