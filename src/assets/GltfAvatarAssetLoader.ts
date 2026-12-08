import { type BufferGeometry, LoadingManager, Material, Mesh, Object3D, type Texture } from 'three';
import { GLTFLoader, type GLTF } from 'three/addons/loaders/GLTFLoader.js';
import { clone as cloneSkeleton } from 'three/addons/utils/SkeletonUtils.js';
import type { VersionedId } from '../format/types.js';
import { versionedKey } from '../format/validation.js';
import type { AvatarAssetRegistry } from '../registry/AvatarAssetRegistry.js';
import type { AvatarAssetLoader, LoadedAvatarAsset } from './AvatarAssetLoader.js';

function cloneMaterial(material: Material | Material[]): Material | Material[] {
  return Array.isArray(material) ? material.map((entry) => entry.clone()) : material.clone();
}

function disposeOwned(root: Object3D): void {
  root.traverse((object) => {
    const mesh = object as Mesh;
    if (!mesh.isMesh) return;
    mesh.geometry.dispose();
    const materials = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
    for (const material of materials) material.dispose();
  });
}

function disposeGltfTemplate(gltf: GLTF): void {
  const geometries = new Set<BufferGeometry>();
  const materials = new Set<Material>();
  const textures = new Set<Texture>();
  const roots = new Set<Object3D>();
  if (gltf.scene) roots.add(gltf.scene);
  for (const scene of gltf.scenes ?? []) {
    if (scene) roots.add(scene);
  }
  for (const root of roots) {
    root.traverse((object) => {
      const mesh = object as Mesh;
      if (!mesh.isMesh) return;
      if (mesh.geometry) geometries.add(mesh.geometry);
      const list = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
      for (const material of list) {
        if (!material) continue;
        materials.add(material);
        for (const value of Object.values(material as unknown as Record<string, unknown>)) {
          if (value && typeof value === 'object' && (value as Texture).isTexture) {
            textures.add(value as Texture);
          }
        }
      }
    });
  }
  for (const texture of textures) texture.dispose();
  for (const material of materials) material.dispose();
  for (const geometry of geometries) geometry.dispose();
}

export class GltfAvatarAssetLoader implements AvatarAssetLoader {
  private readonly loader: GLTFLoader;
  private readonly cache = new Map<string, Promise<GLTF>>();
  private readonly resolved = new Map<string, GLTF>();

  constructor(
    private readonly registry: AvatarAssetRegistry,
    manager?: LoadingManager,
  ) {
    this.loader = new GLTFLoader(manager);
  }

  async load(ref: VersionedId, signal?: AbortSignal): Promise<LoadedAvatarAsset> {
    if (signal?.aborted) throw signal.reason ?? new DOMException('Aborted', 'AbortError');
    const definition = this.registry.requireAsset(ref);
    const key = versionedKey(ref);
    let pending = this.cache.get(key);
    if (!pending) {
      const request = this.loader.loadAsync(definition.uri);
      pending = request;
      this.cache.set(key, request);
      request.then(
        (gltf) => {
          if (this.cache.get(key) === request) {
            this.resolved.set(key, gltf);
          } else {
            disposeGltfTemplate(gltf);
          }
        },
        () => {
          if (this.cache.get(key) === request) {
            this.cache.delete(key);
          }
        },
      );
    }

    const gltf = await pending;
    if (signal?.aborted) throw signal.reason ?? new DOMException('Aborted', 'AbortError');

    const root = cloneSkeleton(gltf.scene);
    root.traverse((object) => {
      const mesh = object as Mesh;
      if (!mesh.isMesh) return;
      mesh.geometry = mesh.geometry.clone();
      mesh.material = cloneMaterial(mesh.material);
    });

    return { root, dispose: () => disposeOwned(root) };
  }

  clearCache(): void {
    const templates = [...this.resolved.values()];
    this.resolved.clear();
    this.cache.clear();
    for (const gltf of templates) {
      disposeGltfTemplate(gltf);
    }
  }
}
