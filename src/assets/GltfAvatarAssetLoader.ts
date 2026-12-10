import { type BufferGeometry, Cache, LoadingManager, Material, Mesh, Object3D, type Texture } from 'three';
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

interface GltfTemplateResources {
  geometries: Set<BufferGeometry>;
  materials: Set<Material>;
  textures: Set<Texture>;
}

function collectGltfTemplateResources(gltf: GLTF): GltfTemplateResources {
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
  return { geometries, materials, textures };
}

interface ManagedGltfEntry {
  readonly promise: Promise<GLTF>;
  resources?: GltfTemplateResources;
  waiters: number;
  liveClones: number;
  evicted: boolean;
  shellDisposed: boolean;
  texturesDisposed: boolean;
}

function releaseManagedEntry(entry: ManagedGltfEntry): void {
  if (!entry.evicted || !entry.resources) return;
  if (entry.waiters === 0 && !entry.shellDisposed) {
    entry.shellDisposed = true;
    for (const material of entry.resources.materials) material.dispose();
    for (const geometry of entry.resources.geometries) geometry.dispose();
  }
  if (entry.waiters === 0 && entry.liveClones === 0 && !entry.texturesDisposed) {
    entry.texturesDisposed = true;
    for (const texture of entry.resources.textures) texture.dispose();
  }
}

export class GltfAvatarAssetLoader implements AvatarAssetLoader {
  private readonly loader: GLTFLoader;
  private readonly cache = new Map<string, ManagedGltfEntry>();
  private readonly uris = new Map<string, string>();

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
    if (this.uris.has(key) && this.uris.get(key) !== definition.uri) {
      this.evictKey(key);
    }

    let entry = this.cache.get(key);
    if (!entry) {
      const request = this.loader.loadAsync(definition.uri);
      const created: ManagedGltfEntry = {
        promise: request,
        waiters: 0,
        liveClones: 0,
        evicted: false,
        shellDisposed: false,
        texturesDisposed: false,
      };
      entry = created;
      this.cache.set(key, created);
      this.uris.set(key, definition.uri);
      request.then(
        (gltf) => {
          created.resources = collectGltfTemplateResources(gltf);
          releaseManagedEntry(created);
        },
        () => {
          if (this.cache.get(key) === created) {
            this.cache.delete(key);
            this.uris.delete(key);
          }
        },
      );
    }

    entry.waiters += 1;
    try {
      const gltf = await entry.promise;
      if (!entry.resources) {
        entry.resources = collectGltfTemplateResources(gltf);
      }
      if (signal?.aborted) throw signal.reason ?? new DOMException('Aborted', 'AbortError');

      const root = cloneSkeleton(gltf.scene);
      root.traverse((object) => {
        const mesh = object as Mesh;
        if (!mesh.isMesh) return;
        mesh.geometry = mesh.geometry.clone();
        mesh.material = cloneMaterial(mesh.material);
      });

      entry.liveClones += 1;
      let cloneDisposed = false;
      const ownedEntry = entry;
      return {
        root,
        dispose: () => {
          if (cloneDisposed) return;
          cloneDisposed = true;
          disposeOwned(root);
          ownedEntry.liveClones = Math.max(0, ownedEntry.liveClones - 1);
          releaseManagedEntry(ownedEntry);
        },
      };
    } finally {
      entry.waiters = Math.max(0, entry.waiters - 1);
      releaseManagedEntry(entry);
    }
  }

  /**
   * Evicts cached GLTF templates/buffers matching a URI, versioned asset key
   * (`"id@version"`), or `VersionedId`. When omitted, evicts all cached entries.
   *
   * Shared GPU textures remain alive while any previously loaded clone is still
   * mounted, and are disposed automatically once the last live clone is disposed.
   */
  evict(uriOrAssetKey?: string | VersionedId): void {
    if (uriOrAssetKey === undefined) {
      this.clearCache();
      return;
    }

    if (typeof uriOrAssetKey !== 'string') {
      this.evictKey(versionedKey(uriOrAssetKey));
      return;
    }

    const keysToEvict = new Set<string>();
    if (this.cache.has(uriOrAssetKey) || this.uris.has(uriOrAssetKey)) {
      keysToEvict.add(uriOrAssetKey);
    }
    for (const [key, uri] of this.uris.entries()) {
      if (uri === uriOrAssetKey) keysToEvict.add(key);
    }

    Cache.remove(uriOrAssetKey);
    for (const key of keysToEvict) {
      this.evictKey(key);
    }
  }

  clearCache(): void {
    const entries = [...this.cache.values()];
    const trackedUris = [...this.uris.values()];
    this.cache.clear();
    this.uris.clear();
    for (const uri of trackedUris) {
      Cache.remove(uri);
    }
    for (const entry of entries) {
      entry.evicted = true;
      releaseManagedEntry(entry);
    }
  }

  private evictKey(key: string): void {
    const uri = this.uris.get(key);
    if (uri !== undefined) {
      Cache.remove(uri);
      this.uris.delete(key);
    }
    const entry = this.cache.get(key);
    if (entry) {
      this.cache.delete(key);
      entry.evicted = true;
      releaseManagedEntry(entry);
    }
  }
}
