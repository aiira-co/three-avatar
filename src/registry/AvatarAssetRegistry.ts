import type {
  AvatarAssetDefinition,
  AvatarAssetPackDefinition,
  AvatarFamilyDefinition,
  AvatarItemDefinition,
  AvatarRigDefinition,
  VersionedId,
} from '../format/types.js';
import {
  validateFamilyDefinition,
  validateItemDefinition,
  validateRigDefinition,
  versionedKey,
} from '../format/validation.js';

export class AvatarRegistryError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'AvatarRegistryError';
  }
}

/**
 * Installed definitions are immutable: they are cloned once on install and
 * deep-frozen, so hot-path getters can hand out the stored object without a
 * per-call clone and without a caller being able to corrupt the registry.
 */
function freezeDefinition<T>(value: T): T {
  if (value === null || typeof value !== 'object' || Object.isFrozen(value)) return value;
  Object.freeze(value);
  for (const entry of Object.values(value as Record<string, unknown>)) freezeDefinition(entry);
  return value;
}

function install<T extends VersionedId>(collection: Map<string, T>, definition: T): void {
  collection.set(versionedKey(definition), freezeDefinition(structuredClone(definition)));
}

function keySet(definitions: readonly VersionedId[] | undefined): Set<string> {
  return new Set((definitions ?? []).map((entry) => versionedKey(entry)));
}

function difference(previous: ReadonlySet<string>, next: ReadonlySet<string>): Set<string> {
  const removed = new Set<string>();
  for (const key of previous) {
    if (!next.has(key)) removed.add(key);
  }
  return removed;
}

export class AvatarAssetRegistry {
  private readonly packs = new Map<string, AvatarAssetPackDefinition>();
  private readonly assets = new Map<string, AvatarAssetDefinition>();
  private readonly rigs = new Map<string, AvatarRigDefinition>();
  private readonly families = new Map<string, AvatarFamilyDefinition>();
  private readonly items = new Map<string, AvatarItemDefinition>();

  install(pack: AvatarAssetPackDefinition): this {
    const packKey = versionedKey(pack);
    if (this.packs.has(packKey)) throw new AvatarRegistryError(`Avatar pack ${packKey} is already installed`);
    this.commitPack(pack, undefined);
    return this;
  }

  /**
   * Atomically installs `pack` or replaces an existing pack with the same
   * versioned ID without corrupting other installed packs. If validation fails
   * or removing an existing definition would break another installed pack, the
   * registry is left unchanged.
   */
  replace(pack: AvatarAssetPackDefinition): void {
    const packKey = versionedKey(pack);
    this.commitPack(pack, this.packs.get(packKey));
  }

  /**
   * Removes an installed pack and all assets, rigs, families, and items it
   * registered, without modifying definitions owned by other packs. Accepts a
   * `VersionedId`, an exact `"id@version"` key, or an unambiguous pack `id`.
   * Returns `false` if no matching pack is installed.
   */
  uninstall(packRef: VersionedId | string): boolean {
    const packKey = this.resolvePackKey(packRef);
    if (!packKey) return false;
    const pack = this.packs.get(packKey);
    if (!pack) return false;

    const removedAssets = keySet(pack.assets);
    const removedRigs = keySet(pack.rigs);
    const removedFamilies = keySet(pack.families);
    this.assertNoDependentsOnRemoved(packKey, removedAssets, removedRigs, removedFamilies, true);

    for (const key of removedAssets) this.assets.delete(key);
    for (const key of removedRigs) this.rigs.delete(key);
    for (const key of removedFamilies) this.families.delete(key);
    for (const item of pack.items ?? []) this.items.delete(versionedKey(item));
    this.packs.delete(packKey);
    return true;
  }

  hasPack(ref: VersionedId | string): boolean {
    return this.resolvePackKey(ref) !== undefined;
  }

  getPack(ref: VersionedId | string): AvatarAssetPackDefinition | undefined {
    const key = this.resolvePackKey(ref);
    return key ? this.packs.get(key) : undefined;
  }

  listPacks(): AvatarAssetPackDefinition[] {
    return [...this.packs.values()];
  }

  getAsset(ref: VersionedId): AvatarAssetDefinition | undefined {
    return this.assets.get(versionedKey(ref));
  }

  requireAsset(ref: VersionedId): AvatarAssetDefinition {
    return this.require(this.assets, ref, 'asset');
  }

  getRig(ref: VersionedId): AvatarRigDefinition | undefined {
    return this.rigs.get(versionedKey(ref));
  }

  requireRig(ref: VersionedId): AvatarRigDefinition {
    return this.require(this.rigs, ref, 'rig');
  }

  getFamily(ref: VersionedId): AvatarFamilyDefinition | undefined {
    return this.families.get(versionedKey(ref));
  }

  requireFamily(ref: VersionedId): AvatarFamilyDefinition {
    return this.require(this.families, ref, 'family');
  }

  /**
   * Resolves a saved avatar's family reference to a family that can render it:
   * the exact version when installed, otherwise an installed family that
   * declares `supersedes` for it. Returns `undefined` when neither exists.
   */
  resolveFamily(ref: VersionedId): AvatarFamilyDefinition | undefined {
    const exact = this.getFamily(ref);
    if (exact) return exact;
    const key = versionedKey(ref);
    return [...this.families.values()].find(
      (family) => family.supersedes?.some((superseded) => versionedKey(superseded) === key) ?? false,
    );
  }

  getItem(ref: VersionedId): AvatarItemDefinition | undefined {
    return this.items.get(versionedKey(ref));
  }

  requireItem(ref: VersionedId): AvatarItemDefinition {
    return this.require(this.items, ref, 'item');
  }

  listFamilies(): AvatarFamilyDefinition[] {
    return [...this.families.values()];
  }

  listItems(): AvatarItemDefinition[] {
    return [...this.items.values()];
  }

  /**
   * Lists all installed items compatible with the given family, including items
   * targeting the family's `wearableFamily` (recursively resolved when installed).
   */
  listCompatibleItems(familyRef: VersionedId): AvatarItemDefinition[] {
    const family = this.requireFamily(familyRef);
    const accepted = this.collectCompatibleFamilyKeys(family);
    const rigKey = versionedKey(family.rig);
    return [...this.items.values()].filter((item) => {
      if (item.compatibility.rig && versionedKey(item.compatibility.rig) !== rigKey) return false;
      return item.compatibility.families.some((candidate) => accepted.has(versionedKey(candidate)));
    });
  }

  private collectCompatibleFamilyKeys(family: AvatarFamilyDefinition): Set<string> {
    const accepted = new Set<string>([versionedKey(family)]);
    let cursor = family.wearableFamily;
    while (cursor) {
      const key = versionedKey(cursor);
      if (accepted.has(key)) break;
      accepted.add(key);
      cursor = this.families.get(key)?.wearableFamily;
    }
    return accepted;
  }

  private resolvePackKey(ref: VersionedId | string): string | undefined {
    if (typeof ref !== 'string') {
      const key = versionedKey(ref);
      return this.packs.has(key) ? key : undefined;
    }
    if (this.packs.has(ref)) return ref;
    const matches: string[] = [];
    for (const [key, pack] of this.packs.entries()) {
      if (pack.id === ref) matches.push(key);
    }
    if (matches.length === 1) return matches[0];
    if (matches.length > 1) {
      throw new AvatarRegistryError(`Ambiguous avatar pack ID "${ref}"; specify an exact version`);
    }
    return undefined;
  }

  private commitPack(pack: AvatarAssetPackDefinition, previous: AvatarAssetPackDefinition | undefined): void {
    const packKey = versionedKey(pack);

    for (const dependency of pack.dependencies ?? []) {
      const depKey = versionedKey(dependency);
      if (depKey === packKey) {
        throw new AvatarRegistryError(`Avatar pack ${packKey} cannot depend on itself`);
      }
      if (!this.packs.has(depKey)) {
        throw new AvatarRegistryError(`Avatar pack ${packKey} requires missing pack ${depKey}`);
      }
    }

    const prevAssets = keySet(previous?.assets);
    const prevRigs = keySet(previous?.rigs);
    const prevFamilies = keySet(previous?.families);
    const prevItems = keySet(previous?.items);

    const collections: Array<[string, readonly VersionedId[], Map<string, unknown>, ReadonlySet<string>]> = [
      ['asset', pack.assets ?? [], this.assets, prevAssets],
      ['rig', pack.rigs ?? [], this.rigs, prevRigs],
      ['family', pack.families ?? [], this.families, prevFamilies],
      ['item', pack.items ?? [], this.items, prevItems],
    ];
    const stagedKeys = new Set<string>();

    for (const [kind, definitions, collection, ownedByPrevious] of collections) {
      for (const definition of definitions) {
        const key = versionedKey(definition);
        const scopedKey = `${kind}:${key}`;
        if ((collection.has(key) && !ownedByPrevious.has(key)) || stagedKeys.has(scopedKey)) {
          throw new AvatarRegistryError(`Duplicate avatar ${kind} ${key}`);
        }
        stagedKeys.add(scopedKey);
      }
    }

    for (const rig of pack.rigs ?? []) validateRigDefinition(rig);
    for (const family of pack.families ?? []) validateFamilyDefinition(family);
    for (const item of pack.items ?? []) validateItemDefinition(item);

    const newAssets = keySet(pack.assets);
    const newRigs = keySet(pack.rigs);
    const newFamilies = keySet(pack.families);

    const hasAsset = (ref: VersionedId) => {
      const key = versionedKey(ref);
      return (this.assets.has(key) && !prevAssets.has(key)) || newAssets.has(key);
    };
    const hasRig = (ref: VersionedId) => {
      const key = versionedKey(ref);
      return (this.rigs.has(key) && !prevRigs.has(key)) || newRigs.has(key);
    };
    const hasFamily = (ref: VersionedId) => {
      const key = versionedKey(ref);
      return (this.families.has(key) && !prevFamilies.has(key)) || newFamilies.has(key);
    };

    for (const family of pack.families ?? []) {
      if (!hasRig(family.rig)) {
        throw new AvatarRegistryError(`Avatar family ${versionedKey(family)} references missing rig ${versionedKey(family.rig)}`);
      }
      if (!hasAsset(family.body.asset)) {
        throw new AvatarRegistryError(`Avatar family ${versionedKey(family)} references missing body asset ${versionedKey(family.body.asset)}`);
      }
    }
    for (const item of pack.items ?? []) {
      if (!hasAsset(item.render.asset)) {
        throw new AvatarRegistryError(`Avatar item ${versionedKey(item)} references missing asset ${versionedKey(item.render.asset)}`);
      }
      for (const family of item.compatibility.families) {
        if (!hasFamily(family)) {
          throw new AvatarRegistryError(`Avatar item ${versionedKey(item)} references missing family ${versionedKey(family)}`);
        }
      }
      if (item.compatibility.rig && !hasRig(item.compatibility.rig)) {
        throw new AvatarRegistryError(`Avatar item ${versionedKey(item)} references missing rig ${versionedKey(item.compatibility.rig)}`);
      }
    }

    if (previous) {
      const removedAssets = difference(prevAssets, newAssets);
      const removedRigs = difference(prevRigs, newRigs);
      const removedFamilies = difference(prevFamilies, newFamilies);
      this.assertNoDependentsOnRemoved(packKey, removedAssets, removedRigs, removedFamilies, false);

      for (const key of prevAssets) this.assets.delete(key);
      for (const key of prevRigs) this.rigs.delete(key);
      for (const key of prevFamilies) this.families.delete(key);
      for (const key of prevItems) this.items.delete(key);
    }

    for (const asset of pack.assets ?? []) install(this.assets, asset);
    for (const rig of pack.rigs ?? []) install(this.rigs, rig);
    for (const family of pack.families ?? []) install(this.families, family);
    for (const item of pack.items ?? []) install(this.items, item);
    this.packs.set(packKey, freezeDefinition(structuredClone(pack)));
  }

  private assertNoDependentsOnRemoved(
    packKey: string,
    removedAssets: ReadonlySet<string>,
    removedRigs: ReadonlySet<string>,
    removedFamilies: ReadonlySet<string>,
    removingPack: boolean,
  ): void {
    const action = removingPack ? 'uninstall' : 'replace';
    for (const [otherKey, otherPack] of this.packs.entries()) {
      if (otherKey === packKey) continue;
      if (removingPack && (otherPack.dependencies ?? []).some((dep) => versionedKey(dep) === packKey)) {
        throw new AvatarRegistryError(`Cannot ${action} avatar pack ${packKey}: required by ${otherKey}`);
      }
      for (const family of otherPack.families ?? []) {
        if (removedRigs.has(versionedKey(family.rig))) {
          throw new AvatarRegistryError(
            `Cannot ${action} avatar pack ${packKey}: rig ${versionedKey(family.rig)} is referenced by family ${versionedKey(family)} in ${otherKey}`,
          );
        }
        if (removedAssets.has(versionedKey(family.body.asset))) {
          throw new AvatarRegistryError(
            `Cannot ${action} avatar pack ${packKey}: asset ${versionedKey(family.body.asset)} is referenced by family ${versionedKey(family)} in ${otherKey}`,
          );
        }
      }
      for (const item of otherPack.items ?? []) {
        if (removedAssets.has(versionedKey(item.render.asset))) {
          throw new AvatarRegistryError(
            `Cannot ${action} avatar pack ${packKey}: asset ${versionedKey(item.render.asset)} is referenced by item ${versionedKey(item)} in ${otherKey}`,
          );
        }
        for (const family of item.compatibility.families) {
          if (removedFamilies.has(versionedKey(family))) {
            throw new AvatarRegistryError(
              `Cannot ${action} avatar pack ${packKey}: family ${versionedKey(family)} is referenced by item ${versionedKey(item)} in ${otherKey}`,
            );
          }
        }
        if (item.compatibility.rig && removedRigs.has(versionedKey(item.compatibility.rig))) {
          throw new AvatarRegistryError(
            `Cannot ${action} avatar pack ${packKey}: rig ${versionedKey(item.compatibility.rig)} is referenced by item ${versionedKey(item)} in ${otherKey}`,
          );
        }
      }
    }
  }

  private require<T extends VersionedId>(collection: Map<string, T>, ref: VersionedId, kind: string): T {
    const key = versionedKey(ref);
    const value = collection.get(key);
    if (!value) throw new AvatarRegistryError(`Unknown avatar ${kind} ${key}`);
    return value;
  }
}
