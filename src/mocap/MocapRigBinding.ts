import {
  Bone,
  Matrix4,
  Object3D,
  Quaternion,
  Skeleton,
  SkinnedMesh,
  Vector3,
} from 'three';
import { normalizeBoneName } from '../rig/AvatarRig.js';
import {
  HAND_FINGER_BONE_IDS,
  resolveHandFingerBone,
  type HandSide,
} from './HandLandmarkSolver.js';

/**
 * Top-down topological list of canonical humanoid body bone IDs supported by the mocap
 * binding and retargeting pipeline. Intermediate bones (`spine1`, `shoulder.*`, `hand.*`,
 * `toes.*`) are included so parent world transforms propagate accurately through the full
 * hierarchy even when only a subset of bones is actively keyed.
 */
export const MOCAP_BODY_BONE_IDS = [
  'hips',
  'spine',
  'spine1',
  'spine2',
  'neck',
  'head',
  'shoulder.left',
  'arm.upper.left',
  'arm.lower.left',
  'hand.left',
  'shoulder.right',
  'arm.upper.right',
  'arm.lower.right',
  'hand.right',
  'leg.upper.left',
  'leg.lower.left',
  'foot.left',
  'toes.left',
  'leg.upper.right',
  'leg.lower.right',
  'foot.right',
  'toes.right',
] as const;

export type MocapBodyBoneId = (typeof MOCAP_BODY_BONE_IDS)[number];

/** Canonical body bone IDs actively driven by `solvePoseLandmarksToRig`. */
export const MOCAP_TRACKED_BODY_BONE_IDS = [
  'hips',
  'spine',
  'spine2',
  'neck',
  'head',
  'arm.upper.left',
  'arm.lower.left',
  'arm.upper.right',
  'arm.lower.right',
  'leg.upper.left',
  'leg.lower.left',
  'foot.left',
  'leg.upper.right',
  'leg.lower.right',
  'foot.right',
] as const;

export type MocapTrackedBodyBoneId = (typeof MOCAP_TRACKED_BODY_BONE_IDS)[number];

export const MOCAP_FINGER_BONE_SET: ReadonlySet<string> = new Set(HAND_FINGER_BONE_IDS);

/**
 * Exhaustive synonym map from canonical mocap bone IDs (`MIXAMO_HUMANOID_RIG_V1`) to
 * Studio lowercase `humanoidRig` IDs (`root`, `leftarm`, `leftupleg`, ...), raw Mixamo
 * joint names (`mixamorigLeftArm`, `mixamorig:LeftArm`), and generic humanoid aliases.
 */
export const MOCAP_BONE_SYNONYMS: Readonly<Record<MocapBodyBoneId, readonly string[]>> = {
  hips: ['hips', 'root', 'Hips', 'mixamorigHips', 'mixamorig:Hips', 'pelvis'],
  spine: ['spine', 'Spine', 'mixamorigSpine', 'mixamorig:Spine'],
  spine1: ['spine1', 'Spine1', 'mixamorigSpine1', 'mixamorig:Spine1'],
  spine2: ['spine2', 'Spine2', 'mixamorigSpine2', 'mixamorig:Spine2', 'chest'],
  neck: ['neck', 'Neck', 'mixamorigNeck', 'mixamorig:Neck'],
  head: ['head', 'Head', 'mixamorigHead', 'mixamorig:Head'],
  'shoulder.left': ['shoulder.left', 'leftshoulder', 'LeftShoulder', 'mixamorigLeftShoulder', 'mixamorig:LeftShoulder'],
  'arm.upper.left': ['arm.upper.left', 'leftarm', 'leftupperarm', 'LeftArm', 'LeftUpperArm', 'mixamorigLeftArm', 'mixamorig:LeftArm'],
  'arm.lower.left': ['arm.lower.left', 'leftforearm', 'leftlowerarm', 'LeftForeArm', 'LeftLowerArm', 'mixamorigLeftForeArm', 'mixamorig:LeftForeArm'],
  'hand.left': ['hand.left', 'lefthand', 'LeftHand', 'mixamorigLeftHand', 'mixamorig:LeftHand'],
  'shoulder.right': ['shoulder.right', 'rightshoulder', 'RightShoulder', 'mixamorigRightShoulder', 'mixamorig:RightShoulder'],
  'arm.upper.right': ['arm.upper.right', 'rightarm', 'rightupperarm', 'RightArm', 'RightUpperArm', 'mixamorigRightArm', 'mixamorig:RightArm'],
  'arm.lower.right': ['arm.lower.right', 'rightforearm', 'rightlowerarm', 'RightForeArm', 'RightLowerArm', 'mixamorigRightForeArm', 'mixamorig:RightForeArm'],
  'hand.right': ['hand.right', 'righthand', 'RightHand', 'mixamorigRightHand', 'mixamorig:RightHand'],
  'leg.upper.left': ['leg.upper.left', 'leftupleg', 'leftupperleg', 'LeftUpLeg', 'LeftUpperLeg', 'mixamorigLeftUpLeg', 'mixamorig:LeftUpLeg'],
  'leg.lower.left': ['leg.lower.left', 'leftleg', 'leftlowerleg', 'LeftLeg', 'LeftLowerLeg', 'mixamorigLeftLeg', 'mixamorig:LeftLeg'],
  'foot.left': ['foot.left', 'leftfoot', 'LeftFoot', 'mixamorigLeftFoot', 'mixamorig:LeftFoot'],
  'toes.left': ['toes.left', 'lefttoebase', 'lefttoes', 'LeftToeBase', 'LeftToes', 'mixamorigLeftToeBase', 'mixamorig:LeftToeBase'],
  'leg.upper.right': ['leg.upper.right', 'rightupleg', 'rightupperleg', 'RightUpLeg', 'RightUpperLeg', 'mixamorigRightUpLeg', 'mixamorig:RightUpLeg'],
  'leg.lower.right': ['leg.lower.right', 'rightleg', 'rightlowerleg', 'RightLeg', 'RightLowerLeg', 'mixamorigRightLeg', 'mixamorig:RightLeg'],
  'foot.right': ['foot.right', 'rightfoot', 'RightFoot', 'mixamorigRightFoot', 'mixamorig:RightFoot'],
  'toes.right': ['toes.right', 'righttoebase', 'righttoes', 'RightToeBase', 'RightToes', 'mixamorigRightToeBase', 'mixamorig:RightToeBase'],
};

const NORMALIZED_SYNONYMS: Readonly<Record<string, ReadonlySet<string>>> = Object.fromEntries(
  Object.entries(MOCAP_BONE_SYNONYMS).map(([id, aliases]) => [
    id,
    new Set(aliases.map((a) => normalizeBoneName(a))),
  ]),
);

/** Anatomical child bone ID used to measure actual bind-pose bone direction. */
const ANATOMICAL_CHILD: Readonly<Partial<Record<MocapBodyBoneId, MocapBodyBoneId>>> = {
  hips: 'spine',
  spine: 'spine1',
  spine1: 'spine2',
  spine2: 'neck',
  neck: 'head',
  'shoulder.left': 'arm.upper.left',
  'arm.upper.left': 'arm.lower.left',
  'arm.lower.left': 'hand.left',
  'shoulder.right': 'arm.upper.right',
  'arm.upper.right': 'arm.lower.right',
  'arm.lower.right': 'hand.right',
  'leg.upper.left': 'leg.lower.left',
  'leg.lower.left': 'foot.left',
  'foot.left': 'toes.left',
  'leg.upper.right': 'leg.lower.right',
  'leg.lower.right': 'foot.right',
  'foot.right': 'toes.right',
};

/**
 * Canonical solver direction (avatar-root space: `+X` character left, `+Y` up, `+Z` front)
 * for limb bones whose bind pose (e.g., 60° A-pose arms or splayed A-stance legs) must be
 * aligned to the solver's canonical T-pose rest directions.
 *
 * Torso, head, shoulders, and feet stay identity-aligned (`undefined` here) so a neutral
 * upright standing pose preserves the rig's natural spine curve and flat-on-floor feet.
 */
const CANONICAL_ALIGN_DIR: Readonly<Partial<Record<MocapBodyBoneId, Vector3>>> = {
  'arm.upper.left': new Vector3(1, 0, 0),
  'arm.lower.left': new Vector3(1, 0, 0),
  'arm.upper.right': new Vector3(-1, 0, 0),
  'arm.lower.right': new Vector3(-1, 0, 0),
  'leg.upper.left': new Vector3(0, -1, 0),
  'leg.lower.left': new Vector3(0, -1, 0),
  'leg.upper.right': new Vector3(0, -1, 0),
  'leg.lower.right': new Vector3(0, -1, 0),
};

const DEFAULT_FALLBACK_DIR: Readonly<Partial<Record<MocapBodyBoneId, Vector3>>> = {
  hips: new Vector3(0, 1, 0),
  spine: new Vector3(0, 1, 0),
  spine1: new Vector3(0, 1, 0),
  spine2: new Vector3(0, 1, 0),
  neck: new Vector3(0, 1, 0),
  head: new Vector3(0, 1, 0),
  'shoulder.left': new Vector3(1, 0, 0),
  'arm.upper.left': new Vector3(1, 0, 0),
  'arm.lower.left': new Vector3(1, 0, 0),
  'hand.left': new Vector3(1, 0, 0),
  'shoulder.right': new Vector3(-1, 0, 0),
  'arm.upper.right': new Vector3(-1, 0, 0),
  'arm.lower.right': new Vector3(-1, 0, 0),
  'hand.right': new Vector3(-1, 0, 0),
  'leg.upper.left': new Vector3(0, -1, 0),
  'leg.lower.left': new Vector3(0, -1, 0),
  'foot.left': new Vector3(0, 0, 1),
  'toes.left': new Vector3(0, 0, 1),
  'leg.upper.right': new Vector3(0, -1, 0),
  'leg.lower.right': new Vector3(0, -1, 0),
  'foot.right': new Vector3(0, 0, 1),
  'toes.right': new Vector3(0, 0, 1),
};

export interface MocapRigLike {
  getBone(semanticId: string): Bone | undefined;
  resolveBone?(sourceName: string): Bone | undefined;
  readonly root?: Object3D;
  readonly skeleton?: Skeleton;
}

export interface MocapBoneBindData {
  readonly boneId: string;
  readonly bone: Bone;
  readonly boneName: string;
  /** Nearest ancestor bone ID present in `MocapRigBindPose.bones`, if any. */
  readonly parentBoneId?: string;
  /** True bind-pose local quaternion. */
  readonly restLocalQuat: Quaternion;
  /** True bind-pose local position. */
  readonly restLocalPos: Vector3;
  /** True bind-pose orientation in avatar-root space. */
  readonly restWorldQuat: Quaternion;
  /** True bind-pose orientation of `bone.parent` in avatar-root space. */
  readonly restParentWorldQuat: Quaternion;
  /**
   * Relative bind-pose rotation from `parentBoneId`'s world frame to `bone.parent`'s world frame.
   * Identity when `bone.parent` is directly `parentBoneId`; captures any unmapped intermediate
   * helper bones between them.
   */
  readonly restFromTrackedParentQuat: Quaternion;
  /** True bind-pose position in avatar-root space. */
  readonly restWorldPos: Vector3;
  /** Unit direction from this bone to its anatomical child in avatar-root space. */
  readonly restWorldDir: Vector3;
  /**
   * Canonical-rest orientation in avatar-root space (`Q_align * restWorldQuat`).
   * Multiplying a world-canonical pose quaternion on the left (`Q_pose * restCanonicalWorldQuat`)
   * produces the bone's exact target orientation in avatar-root space regardless of A-pose,
   * T-pose, `-90° Y` hips, or non-identity bone axes.
   */
  readonly restCanonicalWorldQuat: Quaternion;
  /**
   * For finger bones only: orthonormal basis quaternion mapping canonical finger axes
   * (`+X` palmar flex, `+Y` along digit, `+Z` palm normal) into this bone's local frame.
   */
  readonly fingerBasisLocalQuat?: Quaternion;
}

export interface MocapRigBindPose {
  readonly bones: ReadonlyMap<string, MocapBoneBindData>;
  /** Canonical bone ID -> Three.js `Bone.name` map (for `AnimationClip` track names). */
  readonly boneNameMap: Readonly<Record<string, string>>;
  /** Canonical bone ID -> bind-pose local `Quaternion` map. */
  readonly restLocalQuaternions: Readonly<Record<string, Quaternion>>;
  /** Bind-pose hips height above the lowest foot/ankle/toe bone in avatar-root units. */
  readonly hipsLegHeight: number;
  /** Bind-pose hips Y position in avatar-root space. */
  readonly hipsRestWorldY: number;
  /** Bind-pose lowest foot/ankle/toe Y position in avatar-root space. */
  readonly floorRestWorldY: number;
  /** Inverse orientation of `hips.parent` in avatar-root space. */
  readonly hipsParentWorldInvQuat: Quaternion;
  /** Inverse scale of `hips.parent` in avatar-root space. */
  readonly hipsParentWorldInvScale: Vector3;
  /** Top-down ordered list of resolved bone IDs (body bones first, then finger bones). */
  readonly orderedBoneIds: readonly string[];
}

export interface MocapFrameTransformResult {
  readonly localQuaternions: Map<string, Quaternion>;
  readonly hipsLocalPosition?: Vector3;
}

export interface ApplyMocapFrameOptions {
  /** Coordinate space of `boneRotations`. Auto-detected when omitted. */
  coordinateSpace?: 'world-canonical' | 'legacy-local';
  /** Whether to apply body bones. Default `true`. */
  applyBody?: boolean;
  /** Whether to apply finger bones. Default `true`. */
  applyHands?: boolean;
  /** Whether to apply root/hips position track (`bonePositions['hips']`). Default `true`. */
  applyRootPosition?: boolean;
  /**
   * Reset tracked bones omitted from the current frame back to bind pose so occluded limbs
   * follow their parent cleanly instead of freezing at a stale pose. Default `true`.
   */
  resetMissingToRest?: boolean;
}

export interface MocapFramePoseLike {
  readonly boneRotations: Readonly<Record<string, readonly [number, number, number, number]>>;
  readonly bonePositions?: Readonly<Record<string, readonly [number, number, number]>>;
  readonly coordinateSpace?: 'world-canonical' | 'legacy-local';
  readonly schemaVersion?: 1 | 2;
}

/**
 * Resolves any canonical mocap bone ID (body or finger) against an `AvatarRig` (or rig-like
 * object), supporting `MIXAMO_HUMANOID_RIG_V1`, Studio's lowercase `humanoidRig` (`root`,
 * `leftarm`, `leftupleg`, ...), sanitized/colon Mixamo names, and optional scene traversal.
 */
export function resolveMocapBone(
  rig: MocapRigLike | undefined,
  boneId: string,
  root?: Object3D,
): Bone | undefined {
  if (!rig && !root) return undefined;

  if (MOCAP_FINGER_BONE_SET.has(boneId)) {
    const resolvedFinger = resolveHandFingerBone(rig, boneId);
    if (resolvedFinger) return resolvedFinger;
  }

  if (rig) {
    const direct = rig.getBone(boneId);
    if (direct) return direct;
    if (typeof rig.resolveBone === 'function') {
      const byId = rig.resolveBone(boneId);
      if (byId) return byId;
    }

    const synonyms = MOCAP_BONE_SYNONYMS[boneId as MocapBodyBoneId];
    if (synonyms) {
      for (const alias of synonyms) {
        const byGet = rig.getBone(alias);
        if (byGet) return byGet;
        if (typeof rig.resolveBone === 'function') {
          const byResolve = rig.resolveBone(alias);
          if (byResolve) return byResolve;
        }
      }
    }
  }

  const normalizedTargets = NORMALIZED_SYNONYMS[boneId];
  const fallbackTarget = normalizeBoneName(boneId);
  const matchesBone = (bone: Bone): boolean => {
    const norm = normalizeBoneName(bone.name);
    if (normalizedTargets) return normalizedTargets.has(norm);
    return norm === fallbackTarget;
  };

  if (rig?.skeleton?.bones) {
    for (const bone of rig.skeleton.bones) {
      if (matchesBone(bone)) return bone;
    }
  }

  const searchRoot = root ?? rig?.root;
  if (searchRoot) {
    let found: Bone | undefined;
    searchRoot.traverse((obj) => {
      if (found) return;
      if ((obj as Bone).isBone && matchesBone(obj as Bone)) {
        found = obj as Bone;
      }
    });
    if (found) return found;
  }

  return undefined;
}

function hasValidBoneInverses(skeleton: Skeleton): boolean {
  if (!skeleton.bones.length || skeleton.boneInverses.length !== skeleton.bones.length) {
    return false;
  }
  for (const inv of skeleton.boneInverses) {
    if (!inv) return false;
    const det = inv.determinant();
    if (!Number.isFinite(det) || Math.abs(det) < 1e-12) return false;
  }
  return true;
}

function collectSkeletons(rig: MocapRigLike | undefined, root: Object3D | undefined): Skeleton[] {
  const skeletons = new Set<Skeleton>();
  if (rig?.skeleton) skeletons.add(rig.skeleton);
  const searchRoot = root ?? rig?.root;
  if (searchRoot) {
    searchRoot.traverse((obj) => {
      const skinned = obj as SkinnedMesh;
      if (skinned.isSkinnedMesh && skinned.skeleton) {
        skeletons.add(skinned.skeleton);
      }
    });
  }
  return [...skeletons];
}

function findRootAncestor(obj: Object3D): Object3D {
  let cur = obj;
  while (cur.parent) cur = cur.parent;
  return cur;
}

function computeFingerSideBases(
  side: HandSide,
  handPos: Vector3 | undefined,
  fingerRestWorldPos: ReadonlyMap<string, Vector3>,
  fingerBones: ReadonlyMap<string, { bone: Bone; restWorldQuat: Quaternion }>,
): Map<string, Quaternion> {
  const out = new Map<string, Quaternion>();
  const prefix = `hand.${side}.`;
  const index1 = fingerRestWorldPos.get(`${prefix}index.1`);
  const middle1 = fingerRestWorldPos.get(`${prefix}middle.1`);
  const ring1 = fingerRestWorldPos.get(`${prefix}ring.1`);
  const pinky1 = fingerRestWorldPos.get(`${prefix}pinky.1`);

  let palmFwd: Vector3 | undefined;
  const knuckleAnchor = middle1 ?? index1 ?? ring1 ?? pinky1;
  if (handPos && knuckleAnchor) {
    const d = knuckleAnchor.clone().sub(handPos);
    if (d.lengthSq() > 1e-8) palmFwd = d.normalize();
  }

  let across: Vector3 | undefined;
  const radial = index1 ?? middle1;
  const ulnar = pinky1 ?? ring1;
  if (radial && ulnar && radial !== ulnar) {
    const d = radial.clone().sub(ulnar);
    if (d.lengthSq() > 1e-8) across = d.normalize();
  }

  if (!palmFwd || !across) {
    return out;
  }

  // Right-handed anatomical invariant:
  //   Left hand:  palmFwd x (index - pinky) points out of the palmar surface.
  //   Right hand: (index - pinky) x palmFwd points out of the palmar surface.
  const palmNormalWorld = side === 'left'
    ? new Vector3().crossVectors(palmFwd, across)
    : new Vector3().crossVectors(across, palmFwd);
  if (palmNormalWorld.lengthSq() < 1e-8) return out;
  palmNormalWorld.normalize();

  // Positive rotation around flexAxis swings palmFwd -> palmNormalWorld (palmar curl).
  const flexAxisWorld = new Vector3().crossVectors(palmFwd, palmNormalWorld);
  if (flexAxisWorld.lengthSq() < 1e-8) return out;
  flexAxisWorld.normalize();

  const alongWorld = new Vector3().crossVectors(palmNormalWorld, flexAxisWorld).normalize();
  const invWorldQ = new Quaternion();
  const localX = new Vector3();
  const localY = new Vector3();
  const localZ = new Vector3();
  const basisMat = new Matrix4();

  for (const [boneId, entry] of fingerBones.entries()) {
    if (!boneId.startsWith(prefix)) continue;
    invWorldQ.copy(entry.restWorldQuat).invert();
    localX.copy(flexAxisWorld).applyQuaternion(invWorldQ).normalize();
    localY.copy(alongWorld).applyQuaternion(invWorldQ).normalize();
    localZ.copy(palmNormalWorld).applyQuaternion(invWorldQ).normalize();
    basisMat.makeBasis(localX, localY, localZ);
    out.set(boneId, new Quaternion().setFromRotationMatrix(basisMat).normalize());
  }

  return out;
}

/**
 * Captures the avatar's true GLB bind pose without visual popping:
 * 1. Snapshots all current bone local transforms (`position`, `quaternion`, `scale`).
 * 2. Calls `skeleton.pose()` on all skeletons under `root` to restore true bind pose.
 * 3. Measures every resolved body & finger bone in avatar-root space (local rest, world rest,
 *    actual child direction, canonical T-pose alignment `restCanonicalWorldQuat`, leg height
 *    for root motion scaling, and rig-derived palmar finger curl axes).
 * 4. Restores the pre-capture bone transform snapshot verbatim.
 */
export function captureMocapBindPose(
  rig: MocapRigLike,
  root?: Object3D,
): MocapRigBindPose {
  const avatarRoot = root ?? rig.root;
  const skeletons = collectSkeletons(rig, avatarRoot);

  // Resolve all candidate bones before posing so we know every bone to snapshot.
  const resolvedBones = new Map<string, Bone>();
  for (const boneId of MOCAP_BODY_BONE_IDS) {
    const bone = resolveMocapBone(rig, boneId, avatarRoot);
    if (bone) resolvedBones.set(boneId, bone);
  }
  for (const boneId of HAND_FINGER_BONE_IDS) {
    const bone = resolveMocapBone(rig, boneId, avatarRoot);
    if (bone) resolvedBones.set(boneId, bone);
  }

  // Snapshot all skeleton bones + resolved bones before calling skeleton.pose().
  const snapshotBones = new Set<Bone>();
  for (const skel of skeletons) {
    for (const b of skel.bones) snapshotBones.add(b);
  }
  for (const b of resolvedBones.values()) snapshotBones.add(b);

  const savedTransforms: { bone: Bone; pos: Vector3; quat: Quaternion; scale: Vector3 }[] = [];
  for (const bone of snapshotBones) {
    savedTransforms.push({
      bone,
      pos: bone.position.clone(),
      quat: bone.quaternion.clone(),
      scale: bone.scale.clone(),
    });
  }

  const updateRoots = new Set<Object3D>();
  if (avatarRoot) updateRoots.add(findRootAncestor(avatarRoot));
  for (const bone of snapshotBones) updateRoots.add(findRootAncestor(bone));

  const bonesMap = new Map<string, MocapBoneBindData>();
  const boneNameMap: Record<string, string> = {};
  const restLocalQuaternions: Record<string, Quaternion> = {};
  let hipsLegHeight = 0.84;
  let hipsRestWorldY = 0.84;
  let floorRestWorldY = 0;
  const hipsParentWorldInvQuat = new Quaternion();
  const hipsParentWorldInvScale = new Vector3(1, 1, 1);
  const orderedBoneIds: string[] = [];

  try {
    for (const skel of skeletons) {
      if (hasValidBoneInverses(skel)) {
        skel.pose();
      }
    }
    for (const r of updateRoots) r.updateMatrixWorld(true);

    // Avatar-root transform so all bind measurements are invariant to scene placement/rotation.
    const rootPos = new Vector3();
    const rootQuat = new Quaternion();
    const rootScale = new Vector3(1, 1, 1);
    const rootMatInv = new Matrix4();
    if (avatarRoot) {
      avatarRoot.matrixWorld.decompose(rootPos, rootQuat, rootScale);
      rootMatInv.copy(avatarRoot.matrixWorld).invert();
    }
    const rootQuatInv = rootQuat.clone().invert();

    const getAvatarSpacePos = (obj: Object3D): Vector3 => {
      const p = new Vector3();
      obj.getWorldPosition(p);
      if (avatarRoot) p.applyMatrix4(rootMatInv);
      return p;
    };

    const getAvatarSpaceQuat = (obj: Object3D): Quaternion => {
      const q = new Quaternion();
      obj.getWorldQuaternion(q);
      if (avatarRoot) q.premultiply(rootQuatInv);
      return q.normalize();
    };

    const getAvatarSpaceScale = (obj: Object3D): Vector3 => {
      const s = new Vector3(1, 1, 1);
      obj.getWorldScale(s);
      if (avatarRoot) {
        s.set(
          Math.abs(rootScale.x) > 1e-8 ? s.x / rootScale.x : s.x,
          Math.abs(rootScale.y) > 1e-8 ? s.y / rootScale.y : s.y,
          Math.abs(rootScale.z) > 1e-8 ? s.z / rootScale.z : s.z,
        );
      }
      return s;
    };

    // Map Three.js Bone instance -> canonical ID for parent lookup.
    const boneToId = new Map<Bone, string>();
    for (const [id, bone] of resolvedBones.entries()) {
      if (!boneToId.has(bone)) boneToId.set(bone, id);
    }

    // Measure avatar-space world positions & quaternions for every resolved bone.
    const restWorldPosMap = new Map<string, Vector3>();
    const restWorldQuatMap = new Map<string, Quaternion>();
    const fingerEntryMap = new Map<string, { bone: Bone; restWorldQuat: Quaternion }>();
    for (const [id, bone] of resolvedBones.entries()) {
      const wp = getAvatarSpacePos(bone);
      const wq = getAvatarSpaceQuat(bone);
      restWorldPosMap.set(id, wp);
      restWorldQuatMap.set(id, wq);
      if (MOCAP_FINGER_BONE_SET.has(id)) {
        fingerEntryMap.set(id, { bone, restWorldQuat: wq });
      }
    }

    // Compute rig-derived palmar curl bases for left and right fingers.
    const fingerBases = new Map<string, Quaternion>();
    for (const side of ['left', 'right'] as const) {
      const sideBases = computeFingerSideBases(
        side,
        restWorldPosMap.get(`hand.${side}`),
        restWorldPosMap,
        fingerEntryMap,
      );
      for (const [id, q] of sideBases.entries()) fingerBases.set(id, q);
    }

    const allCandidateIds: readonly string[] = [...MOCAP_BODY_BONE_IDS, ...HAND_FINGER_BONE_IDS];
    for (const boneId of allCandidateIds) {
      const bone = resolvedBones.get(boneId);
      if (!bone) continue;
      orderedBoneIds.push(boneId);

      const restLocalQuat = bone.quaternion.clone().normalize();
      const restLocalPos = bone.position.clone();
      const restWorldQuat = restWorldQuatMap.get(boneId)!.clone();
      const restWorldPos = restWorldPosMap.get(boneId)!.clone();
      const restParentWorldQuat = bone.parent && bone.parent !== avatarRoot
        ? getAvatarSpaceQuat(bone.parent)
        : new Quaternion();

      // Walk up Three.js parent chain to find nearest resolved mocap ancestor bone.
      let parentBoneId: string | undefined;
      let cursor = bone.parent;
      while (cursor && cursor !== avatarRoot) {
        if ((cursor as Bone).isBone) {
          const ancestorId = boneToId.get(cursor as Bone);
          if (ancestorId && ancestorId !== boneId) {
            parentBoneId = ancestorId;
            break;
          }
        }
        cursor = cursor.parent;
      }

      const restFromTrackedParentQuat = new Quaternion();
      if (parentBoneId) {
        const trackedParentWorldQ = restWorldQuatMap.get(parentBoneId);
        if (trackedParentWorldQ) {
          restFromTrackedParentQuat
            .copy(trackedParentWorldQ)
            .invert()
            .multiply(restParentWorldQuat)
            .normalize();
        }
      }

      // Measure actual bind-pose direction toward anatomical child (or direct Bone child).
      let restWorldDir: Vector3 | undefined;
      const anatomicalChildId = ANATOMICAL_CHILD[boneId as MocapBodyBoneId];
      if (anatomicalChildId) {
        const childPos = restWorldPosMap.get(anatomicalChildId);
        if (childPos) {
          const diff = childPos.clone().sub(restWorldPos);
          if (diff.lengthSq() > 1e-8) restWorldDir = diff.normalize();
        }
      }
      if (!restWorldDir && boneId === 'spine') {
        const spine2Pos = restWorldPosMap.get('spine2');
        if (spine2Pos) {
          const diff = spine2Pos.clone().sub(restWorldPos);
          if (diff.lengthSq() > 1e-8) restWorldDir = diff.normalize();
        }
      }
      if (!restWorldDir) {
        for (const child of bone.children) {
          if ((child as Bone).isBone) {
            const diff = getAvatarSpacePos(child).sub(restWorldPos);
            if (diff.lengthSq() > 1e-8) {
              restWorldDir = diff.normalize();
              break;
            }
          }
        }
      }
      if (!restWorldDir) {
        restWorldDir = (DEFAULT_FALLBACK_DIR[boneId as MocapBodyBoneId] ?? new Vector3(0, 1, 0)).clone();
      }

      // Align limb bind directions (e.g. A-pose arms ~60° down, splayed legs) to canonical T-pose.
      const canonDir = CANONICAL_ALIGN_DIR[boneId as MocapBodyBoneId];
      const restCanonicalWorldQuat = restWorldQuat.clone();
      if (canonDir) {
        const qAlign = new Quaternion().setFromUnitVectors(restWorldDir, canonDir);
        restCanonicalWorldQuat.premultiply(qAlign).normalize();
      }

      bonesMap.set(boneId, {
        boneId,
        bone,
        boneName: bone.name,
        parentBoneId,
        restLocalQuat,
        restLocalPos,
        restWorldQuat,
        restParentWorldQuat,
        restFromTrackedParentQuat,
        restWorldPos,
        restWorldDir,
        restCanonicalWorldQuat,
        fingerBasisLocalQuat: fingerBases.get(boneId),
      });

      boneNameMap[boneId] = bone.name;
      restLocalQuaternions[boneId] = restLocalQuat.clone();
    }

    // Hips root-motion calibration: leg height and parent inverse transform.
    const hipsData = bonesMap.get('hips');
    if (hipsData) {
      hipsRestWorldY = hipsData.restWorldPos.y;
      const footCandidates = [
        restWorldPosMap.get('toes.left')?.y,
        restWorldPosMap.get('toes.right')?.y,
        restWorldPosMap.get('foot.left')?.y,
        restWorldPosMap.get('foot.right')?.y,
      ].filter((y): y is number => y !== undefined && Number.isFinite(y));

      if (footCandidates.length > 0) {
        floorRestWorldY = Math.min(...footCandidates);
        const measured = hipsRestWorldY - floorRestWorldY;
        if (measured > 0.05) {
          hipsLegHeight = measured;
        }
      } else if (hipsRestWorldY > 0.05) {
        floorRestWorldY = 0;
        hipsLegHeight = hipsRestWorldY;
      }

      hipsParentWorldInvQuat.copy(hipsData.restParentWorldQuat).invert().normalize();
      if (hipsData.bone.parent && hipsData.bone.parent !== avatarRoot) {
        const parentScale = getAvatarSpaceScale(hipsData.bone.parent);
        hipsParentWorldInvScale.set(
          Math.abs(parentScale.x) > 1e-8 ? 1 / parentScale.x : 1,
          Math.abs(parentScale.y) > 1e-8 ? 1 / parentScale.y : 1,
          Math.abs(parentScale.z) > 1e-8 ? 1 / parentScale.z : 1,
        );
      }
    }
  } finally {
    // Always restore pre-capture bone transforms so the avatar never pops visually.
    for (const saved of savedTransforms) {
      saved.bone.position.copy(saved.pos);
      saved.bone.quaternion.copy(saved.quat);
      saved.bone.scale.copy(saved.scale);
    }
    for (const r of updateRoots) r.updateMatrixWorld(true);
  }

  return {
    bones: bonesMap,
    boneNameMap,
    restLocalQuaternions,
    hipsLegHeight,
    hipsRestWorldY,
    floorRestWorldY,
    hipsParentWorldInvQuat,
    hipsParentWorldInvScale,
    orderedBoneIds,
  };
}

/**
 * Restores bones in `bindPose` back to their true bind-pose local transforms.
 */
export function restoreMocapBindPose(
  bindPose: MocapRigBindPose,
  options: { body?: boolean; fingers?: boolean } = {},
): void {
  const restoreBody = options.body ?? true;
  const restoreFingers = options.fingers ?? true;
  for (const data of bindPose.bones.values()) {
    const isFinger = MOCAP_FINGER_BONE_SET.has(data.boneId);
    if (isFinger ? !restoreFingers : !restoreBody) continue;
    data.bone.quaternion.copy(data.restLocalQuat);
    if (data.boneId === 'hips') {
      data.bone.position.copy(data.restLocalPos);
    }
  }
}

/**
 * Detects whether a frame uses the v2 `'world-canonical'` coordinate convention or legacy
 * v1 bone-local deltas (`rest * delta`).
 */
export function inferFrameCoordinateSpace(
  frame: MocapFramePoseLike,
  override?: 'world-canonical' | 'legacy-local',
): 'world-canonical' | 'legacy-local' {
  if (override) return override;
  if (frame.coordinateSpace) return frame.coordinateSpace;
  if (frame.schemaVersion === 2) return 'world-canonical';
  if (frame.boneRotations['hips'] || frame.bonePositions) return 'world-canonical';
  return 'legacy-local';
}

/**
 * Pure top-down solver computing local bone quaternions (and optional `hips` local position)
 * for a single mocap frame against `bindPose` without mutating the scene graph.
 *
 * Used identically by `applyMocapFrameToAvatar` (live/review) and `buildAnimationClipFromFrames`
 * (baked `AnimationClip` / GLB export).
 */
export function computeMocapFrameLocalTransforms(
  bindPose: MocapRigBindPose,
  frame: MocapFramePoseLike,
  options: ApplyMocapFrameOptions = {},
): MocapFrameTransformResult {
  const applyBody = options.applyBody ?? true;
  const applyHands = options.applyHands ?? true;
  const applyRootPosition = options.applyRootPosition ?? true;
  const resetMissingToRest = options.resetMissingToRest ?? true;
  const space = inferFrameCoordinateSpace(frame, options.coordinateSpace);

  const localQuaternions = new Map<string, Quaternion>();
  const curWorldQuats = new Map<string, Quaternion>();
  const tempPose = new Quaternion();
  const tempTargetWorld = new Quaternion();
  const tempParentWorld = new Quaternion();
  const tempLocal = new Quaternion();
  const tempBasisInv = new Quaternion();

  for (const boneId of bindPose.orderedBoneIds) {
    const data = bindPose.bones.get(boneId);
    if (!data) continue;
    const isFinger = MOCAP_FINGER_BONE_SET.has(boneId);
    if (isFinger ? !applyHands : !applyBody) {
      // Keep parent world propagation accurate using bind pose for disabled channels.
      if (!isFinger) {
        if (data.parentBoneId && curWorldQuats.has(data.parentBoneId)) {
          tempParentWorld
            .copy(curWorldQuats.get(data.parentBoneId)!)
            .multiply(data.restFromTrackedParentQuat);
        } else {
          tempParentWorld.copy(data.restParentWorldQuat);
        }
        curWorldQuats.set(boneId, tempParentWorld.clone().multiply(data.restLocalQuat).normalize());
      }
      continue;
    }

    const tuple = frame.boneRotations[boneId];

    if (isFinger) {
      if (!tuple) {
        if (resetMissingToRest) {
          localQuaternions.set(boneId, data.restLocalQuat.clone());
        }
        continue;
      }
      tempPose.set(tuple[0], tuple[1], tuple[2], tuple[3]).normalize();
      if (space === 'world-canonical' && data.fingerBasisLocalQuat) {
        // Conjugate canonical finger delta (+X palmar flex, +Z spread) into bone's local basis.
        tempBasisInv.copy(data.fingerBasisLocalQuat).invert();
        tempLocal
          .copy(data.fingerBasisLocalQuat)
          .multiply(tempPose)
          .multiply(tempBasisInv)
          .normalize();
        localQuaternions.set(
          boneId,
          data.restLocalQuat.clone().multiply(tempLocal).normalize(),
        );
      } else {
        localQuaternions.set(
          boneId,
          data.restLocalQuat.clone().multiply(tempPose).normalize(),
        );
      }
      continue;
    }

    // Body bone: determine parent's current world orientation in avatar-root space.
    if (data.parentBoneId && curWorldQuats.has(data.parentBoneId)) {
      tempParentWorld
        .copy(curWorldQuats.get(data.parentBoneId)!)
        .multiply(data.restFromTrackedParentQuat)
        .normalize();
    } else {
      tempParentWorld.copy(data.restParentWorldQuat);
    }

    if (!tuple) {
      if (resetMissingToRest) {
        localQuaternions.set(boneId, data.restLocalQuat.clone());
      }
      curWorldQuats.set(boneId, tempParentWorld.clone().multiply(data.restLocalQuat).normalize());
      continue;
    }

    tempPose.set(tuple[0], tuple[1], tuple[2], tuple[3]).normalize();

    if (space === 'legacy-local') {
      const qLocal = data.restLocalQuat.clone().multiply(tempPose).normalize();
      localQuaternions.set(boneId, qLocal);
      curWorldQuats.set(boneId, tempParentWorld.clone().multiply(qLocal).normalize());
      continue;
    }

    // v2 world-canonical top-down retargeting:
    //   Q_target_world = Q_pose_world * Q_canon_rest_world
    //   Q_local        = Q_parent_current_world^-1 * Q_target_world
    tempTargetWorld.copy(tempPose).multiply(data.restCanonicalWorldQuat).normalize();
    tempLocal.copy(tempParentWorld).invert().multiply(tempTargetWorld).normalize();
    localQuaternions.set(boneId, tempLocal.clone());
    curWorldQuats.set(boneId, tempTargetWorld.clone());
  }

  let hipsLocalPosition: Vector3 | undefined;
  const hipsData = bindPose.bones.get('hips');
  if (applyBody && applyRootPosition && hipsData) {
    const posTuple = frame.bonePositions?.['hips'];
    if (posTuple) {
      const scale = bindPose.hipsLegHeight;
      const dx = Number.isFinite(posTuple[0]) ? posTuple[0] * scale : 0;
      const dyRaw = Number.isFinite(posTuple[1]) ? posTuple[1] * scale : 0;
      const dz = Number.isFinite(posTuple[2]) ? posTuple[2] * scale : 0;
      // Floor clamp: prevent hips from sinking below floor plane.
      const minDy = -(bindPose.hipsLegHeight * 0.72);
      const dy = Math.max(minDy, dyRaw);
      const localDelta = new Vector3(dx, dy, dz)
        .applyQuaternion(bindPose.hipsParentWorldInvQuat)
        .multiply(bindPose.hipsParentWorldInvScale);
      hipsLocalPosition = hipsData.restLocalPos.clone().add(localDelta);
    } else if (resetMissingToRest) {
      hipsLocalPosition = hipsData.restLocalPos.clone();
    }
  }

  return { localQuaternions, hipsLocalPosition };
}

/**
 * Applies a single mocap frame (world-canonical v2 or legacy v1) to the avatar's bones
 * top-down using its captured `MocapRigBindPose`.
 */
export function applyMocapFrameToAvatar(
  bindPose: MocapRigBindPose,
  frame: MocapFramePoseLike,
  options: ApplyMocapFrameOptions = {},
): void {
  const { localQuaternions, hipsLocalPosition } = computeMocapFrameLocalTransforms(
    bindPose,
    frame,
    options,
  );
  for (const [boneId, q] of localQuaternions.entries()) {
    const data = bindPose.bones.get(boneId);
    if (data) data.bone.quaternion.copy(q);
  }
  if (hipsLocalPosition) {
    const hipsData = bindPose.bones.get('hips');
    if (hipsData) hipsData.bone.position.copy(hipsLocalPosition);
  }
}
