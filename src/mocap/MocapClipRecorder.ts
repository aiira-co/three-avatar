import {
  AnimationClip,
  type KeyframeTrack,
  Quaternion,
  QuaternionKeyframeTrack,
  VectorKeyframeTrack,
} from 'three';
import {
  computeMocapFrameLocalTransforms,
  type MocapRigBindPose,
} from './MocapRigBinding.js';
import type { MocapRootHints } from './PoseLandmarkSolver.js';

export interface RecordedMocapFrame {
  time: number;
  boneRotations: Record<string, [number, number, number, number]>;
  /** Optional root/bone position deltas `[dx, dy, dz]` (e.g. `'hips'` in normalized leg-height units). */
  bonePositions?: Record<string, [number, number, number]>;
  faceChannels?: Record<string, number>;
  /** Coordinate space of `boneRotations`. `'world-canonical'` for v2 frames; omitted/`'legacy-local'` for v1. */
  coordinateSpace?: 'world-canonical' | 'legacy-local';
  /** Optional transient 2D cues consumed by `postProcessMocapFrames` and stripped during quantization. */
  rootHints?: MocapRootHints;
}

export interface SavedMocapClipData {
  version: 1;
  /** Optional retargeting schema version (`2` = world-canonical rig-aware frames; omitted/`1` = legacy v1). */
  schemaVersion?: 1 | 2;
  /** Optional clip-level coordinate space hint (`'world-canonical'` or `'legacy-local'`). */
  coordinateSpace?: 'world-canonical' | 'legacy-local';
  id: string;
  name: string;
  createdAt: number;
  updatedAt: number;
  duration: number;
  fps: number;
  frames: RecordedMocapFrame[];
}

export interface BuildMocapClipOptions {
  name?: string;
  /**
   * True bind pose captured via `captureMocapBindPose(rig, root)`.
   * Enables top-down world-canonical retargeting (handling A-pose, `-90° Y` hips,
   * parent rotation compensation, finger palmar curl axes, and hips root translation).
   */
  bindPose?: MocapRigBindPose;
  /** Explicit coordinate space override (`'world-canonical'` or `'legacy-local'`). Auto-detected when omitted. */
  coordinateSpace?: 'world-canonical' | 'legacy-local';
  /** Include root `hips` `VectorKeyframeTrack` when `bonePositions['hips']` is present. Default `true`. */
  includeRootPosition?: boolean;
  /** Legacy bone ID -> `Bone.name` map (fallback when `bindPose` is omitted). */
  boneNameMap?: Readonly<Record<string, string>>;
  /** Legacy bone ID -> rest local `Quaternion` map (fallback when `bindPose` is omitted). */
  restBoneQuaternions?: Readonly<Record<string, Quaternion>>;
}

function roundDecimals(value: number, factor: number): number {
  return Math.round(value * factor) / factor;
}

/**
 * Quantizes recorded mocap frames cleanly for compact IndexedDB/JSON persistence
 * while re-normalizing quaternions, preserving `bonePositions` & `coordinateSpace`,
 * stripping transient `rootHints`, and dropping negligible (`<= 0.005`) face residuals.
 */
export function quantizeMocapFrames(frames: readonly RecordedMocapFrame[]): RecordedMocapFrame[] {
  const qTemp = new Quaternion();
  return frames.map((frame) => {
    const boneRotations: Record<string, [number, number, number, number]> = {};
    for (const [boneId, quat] of Object.entries(frame.boneRotations)) {
      qTemp.set(quat[0], quat[1], quat[2], quat[3]);
      if (qTemp.lengthSq() > 1e-10) qTemp.normalize();
      else qTemp.identity();
      boneRotations[boneId] = [
        roundDecimals(qTemp.x, 1e4),
        roundDecimals(qTemp.y, 1e4),
        roundDecimals(qTemp.z, 1e4),
        roundDecimals(qTemp.w, 1e4),
      ];
    }
    let bonePositions: Record<string, [number, number, number]> | undefined;
    if (frame.bonePositions) {
      const cleanedPos: Record<string, [number, number, number]> = {};
      for (const [boneId, pos] of Object.entries(frame.bonePositions)) {
        if (
          Number.isFinite(pos[0])
          && Number.isFinite(pos[1])
          && Number.isFinite(pos[2])
        ) {
          cleanedPos[boneId] = [
            roundDecimals(pos[0], 1e4),
            roundDecimals(pos[1], 1e4),
            roundDecimals(pos[2], 1e4),
          ];
        }
      }
      if (Object.keys(cleanedPos).length > 0) bonePositions = cleanedPos;
    }
    let faceChannels: Record<string, number> | undefined;
    if (frame.faceChannels) {
      const cleaned: Record<string, number> = {};
      for (const [ch, val] of Object.entries(frame.faceChannels)) {
        if (!Number.isFinite(val)) continue;
        const clamped = Math.max(0, Math.min(1, roundDecimals(val, 1e3)));
        if (clamped > 0.005) cleaned[ch] = clamped;
      }
      if (Object.keys(cleaned).length > 0) faceChannels = cleaned;
    }
    return {
      time: Math.max(0, roundDecimals(frame.time, 1e4)),
      boneRotations,
      ...(bonePositions ? { bonePositions } : {}),
      ...(faceChannels ? { faceChannels } : {}),
      ...(frame.coordinateSpace ? { coordinateSpace: frame.coordinateSpace } : {}),
    };
  });
}

/**
 * Validates and normalizes an unknown JSON/IndexedDB record into a `SavedMocapClipData`.
 * Preserves v2 `schemaVersion`, `coordinateSpace`, and `bonePositions` while staying
 * fully backward-compatible with legacy v1 clips.
 */
export function parseSavedMocapClip(raw: unknown): SavedMocapClipData | undefined {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return undefined;
  const obj = raw as Record<string, unknown>;
  if (obj['version'] !== 1) return undefined;
  const id = typeof obj['id'] === 'string' ? obj['id'].trim() : '';
  const name = typeof obj['name'] === 'string' ? obj['name'].trim() : '';
  const createdAt = obj['createdAt'];
  const updatedAt = obj['updatedAt'];
  const fps = obj['fps'];
  const rawFrames = obj['frames'];
  if (
    !id
    || !name
    || typeof createdAt !== 'number'
    || !Number.isFinite(createdAt)
    || typeof updatedAt !== 'number'
    || !Number.isFinite(updatedAt)
    || typeof fps !== 'number'
    || !Number.isFinite(fps)
    || fps <= 0
    || !Array.isArray(rawFrames)
    || rawFrames.length === 0
  ) {
    return undefined;
  }

  const clipSchemaVersion = obj['schemaVersion'] === 2 ? 2 : obj['schemaVersion'] === 1 ? 1 : undefined;
  const clipCoordSpace = obj['coordinateSpace'] === 'world-canonical' || obj['coordinateSpace'] === 'legacy-local'
    ? obj['coordinateSpace']
    : undefined;

  const parsedFrames: RecordedMocapFrame[] = [];
  for (const item of rawFrames) {
    if (!item || typeof item !== 'object' || Array.isArray(item)) return undefined;
    const f = item as Record<string, unknown>;
    if (typeof f['time'] !== 'number' || !Number.isFinite(f['time']) || f['time'] < 0) return undefined;
    const rawRots = f['boneRotations'];
    if (!rawRots || typeof rawRots !== 'object' || Array.isArray(rawRots)) return undefined;
    const boneRotations: Record<string, [number, number, number, number]> = {};
    for (const [boneId, tuple] of Object.entries(rawRots as Record<string, unknown>)) {
      if (!Array.isArray(tuple) || tuple.length !== 4) continue;
      const x = Number(tuple[0]);
      const y = Number(tuple[1]);
      const z = Number(tuple[2]);
      const w = Number(tuple[3]);
      if (Number.isFinite(x) && Number.isFinite(y) && Number.isFinite(z) && Number.isFinite(w)) {
        boneRotations[boneId] = [x, y, z, w];
      }
    }
    let bonePositions: Record<string, [number, number, number]> | undefined;
    if (f['bonePositions'] && typeof f['bonePositions'] === 'object' && !Array.isArray(f['bonePositions'])) {
      bonePositions = {};
      for (const [boneId, tuple] of Object.entries(f['bonePositions'] as Record<string, unknown>)) {
        if (!Array.isArray(tuple) || tuple.length !== 3) continue;
        const x = Number(tuple[0]);
        const y = Number(tuple[1]);
        const z = Number(tuple[2]);
        if (Number.isFinite(x) && Number.isFinite(y) && Number.isFinite(z)) {
          bonePositions[boneId] = [x, y, z];
        }
      }
      if (Object.keys(bonePositions).length === 0) bonePositions = undefined;
    }
    let faceChannels: Record<string, number> | undefined;
    if (f['faceChannels'] && typeof f['faceChannels'] === 'object' && !Array.isArray(f['faceChannels'])) {
      faceChannels = {};
      for (const [ch, val] of Object.entries(f['faceChannels'] as Record<string, unknown>)) {
        if (typeof val === 'number' && Number.isFinite(val)) {
          faceChannels[ch] = Math.max(0, Math.min(1, val));
        }
      }
    }
    const frameCoordSpace = f['coordinateSpace'] === 'world-canonical' || f['coordinateSpace'] === 'legacy-local'
      ? f['coordinateSpace']
      : clipCoordSpace;

    parsedFrames.push({
      time: f['time'],
      boneRotations,
      ...(bonePositions ? { bonePositions } : {}),
      ...(faceChannels && Object.keys(faceChannels).length > 0 ? { faceChannels } : {}),
      ...(frameCoordSpace ? { coordinateSpace: frameCoordSpace } : {}),
    });
  }

  parsedFrames.sort((a, b) => a.time - b.time);
  const quantized = quantizeMocapFrames(parsedFrames);
  const duration = quantized.length > 0 ? quantized[quantized.length - 1]!.time : 0;
  return {
    version: 1,
    ...(clipSchemaVersion ? { schemaVersion: clipSchemaVersion } : {}),
    ...(clipCoordSpace ? { coordinateSpace: clipCoordSpace } : {}),
    id,
    name,
    createdAt,
    updatedAt,
    duration,
    fps,
    frames: quantized,
  };
}

/**
 * Builds a Three.js `AnimationClip` from recorded mocap frames.
 *
 * When `options.bindPose` is provided, converts frames top-down into local bone quaternions
 * (and optional `hips.position` `VectorKeyframeTrack`) using the avatar's true bind pose,
 * enforcing quaternion hemisphere continuity across consecutive keyframes.
 */
export function buildAnimationClipFromFrames(
  frames: readonly RecordedMocapFrame[],
  options: BuildMocapClipOptions = {},
): AnimationClip {
  const clipName = options.name ?? 'MocapRecording';
  if (frames.length === 0) {
    return new AnimationClip(clipName, 0, []);
  }

  const tracks: KeyframeTrack[] = [];
  const duration = frames[frames.length - 1]!.time;

  if (options.bindPose) {
    const bindPose = options.bindPose;
    const includeRootPosition = options.includeRootPosition ?? true;
    const rotTimes = new Map<string, number[]>();
    const rotValues = new Map<string, number[]>();
    const prevQuats = new Map<string, Quaternion>();
    const posTimes: number[] = [];
    const posValues: number[] = [];

    for (const frame of frames) {
      const { localQuaternions, hipsLocalPosition } = computeMocapFrameLocalTransforms(
        bindPose,
        frame,
        {
          coordinateSpace: options.coordinateSpace,
          applyRootPosition: includeRootPosition,
          resetMissingToRest: false,
        },
      );

      for (const [boneId, q] of localQuaternions.entries()) {
        const prev = prevQuats.get(boneId);
        const aligned = q.clone().normalize();
        if (prev && prev.dot(aligned) < 0) {
          aligned.set(-aligned.x, -aligned.y, -aligned.z, -aligned.w);
        }
        prevQuats.set(boneId, aligned);

        let tArr = rotTimes.get(boneId);
        let vArr = rotValues.get(boneId);
        if (!tArr || !vArr) {
          tArr = [];
          vArr = [];
          rotTimes.set(boneId, tArr);
          rotValues.set(boneId, vArr);
        }
        tArr.push(frame.time);
        vArr.push(aligned.x, aligned.y, aligned.z, aligned.w);
      }

      if (includeRootPosition && hipsLocalPosition && frame.bonePositions?.['hips']) {
        posTimes.push(frame.time);
        posValues.push(hipsLocalPosition.x, hipsLocalPosition.y, hipsLocalPosition.z);
      }
    }

    for (const [boneId, times] of rotTimes.entries()) {
      const targetName = options.boneNameMap?.[boneId] ?? bindPose.boneNameMap[boneId] ?? boneId;
      const values = rotValues.get(boneId)!;
      if (times.length > 0) {
        tracks.push(new QuaternionKeyframeTrack(`${targetName}.quaternion`, times, values));
      }
    }

    if (posTimes.length > 0) {
      const hipsTarget = options.boneNameMap?.['hips'] ?? bindPose.boneNameMap['hips'] ?? 'hips';
      tracks.push(new VectorKeyframeTrack(`${hipsTarget}.position`, posTimes, posValues));
    }

    return new AnimationClip(clipName, duration, tracks);
  }

  // Legacy path when no `bindPose` is provided: compose delta onto `restBoneQuaternions` with hemisphere continuity.
  const boneIds = new Set<string>();
  for (const frame of frames) {
    for (const boneId of Object.keys(frame.boneRotations)) {
      boneIds.add(boneId);
    }
  }

  const deltaQ = new Quaternion();
  const composedQ = new Quaternion();
  const prevQ = new Quaternion();

  for (const boneId of boneIds) {
    const targetName = options.boneNameMap?.[boneId] ?? boneId;
    const restQ = options.restBoneQuaternions?.[boneId];
    const times: number[] = [];
    const values: number[] = [];
    let hasPrev = false;

    for (const frame of frames) {
      const tuple = frame.boneRotations[boneId];
      if (!tuple) continue;
      times.push(frame.time);
      deltaQ.set(tuple[0], tuple[1], tuple[2], tuple[3]).normalize();
      if (restQ) {
        composedQ.copy(restQ).multiply(deltaQ).normalize();
      } else {
        composedQ.copy(deltaQ);
      }
      if (hasPrev && prevQ.dot(composedQ) < 0) {
        composedQ.set(-composedQ.x, -composedQ.y, -composedQ.z, -composedQ.w);
      }
      prevQ.copy(composedQ);
      hasPrev = true;
      values.push(composedQ.x, composedQ.y, composedQ.z, composedQ.w);
    }

    if (times.length > 0) {
      tracks.push(new QuaternionKeyframeTrack(`${targetName}.quaternion`, times, values));
    }
  }

  return new AnimationClip(clipName, duration, tracks);
}

/**
 * Samples and linearly interpolates recorded ARKit `faceChannels` at `timeSec`.
 */
export function sampleMocapFaceChannelsAt(
  frames: readonly RecordedMocapFrame[],
  timeSec: number,
  loop = true,
): Record<string, number> {
  if (frames.length === 0) return {};
  const duration = frames[frames.length - 1]!.time;
  let t = Number.isFinite(timeSec) ? Math.max(0, timeSec) : 0;
  if (duration > 1e-5) {
    t = loop ? t % duration : Math.min(duration, t);
  } else {
    t = 0;
  }

  let lo = 0;
  let hi = frames.length - 1;
  while (lo < hi - 1) {
    const mid = (lo + hi) >> 1;
    if (frames[mid]!.time <= t) lo = mid;
    else hi = mid;
  }

  const fA = frames[lo]!;
  const fB = frames[hi]!;
  const span = fB.time - fA.time;
  const alpha = span > 1e-5 ? Math.max(0, Math.min(1, (t - fA.time) / span)) : 0;
  const faceA = fA.faceChannels ?? {};
  const faceB = fB.faceChannels ?? {};
  const out: Record<string, number> = {};
  const keys = new Set<string>([...Object.keys(faceA), ...Object.keys(faceB)]);
  for (const key of keys) {
    const va = faceA[key] ?? 0;
    const vb = faceB[key] ?? 0;
    const v = va + (vb - va) * alpha;
    if (v > 0.005) out[key] = v;
  }
  return out;
}

/**
 * Samples and interpolates a full `RecordedMocapFrame` (`boneRotations` via shortest-arc SLERP,
 * `bonePositions` via LERP, and `faceChannels` via LERP) at `timeSec`.
 *
 * When a bone is present in only one bracketing keyframe (occlusion boundary), uses the
 * available keyframe instead of dropping the bone.
 */
export function sampleMocapFrameAt(
  frames: readonly RecordedMocapFrame[],
  timeSec: number,
  loop = true,
): RecordedMocapFrame | undefined {
  if (frames.length === 0) return undefined;
  const duration = frames[frames.length - 1]!.time;
  let t = Number.isFinite(timeSec) ? Math.max(0, timeSec) : 0;
  if (duration > 1e-5) {
    t = loop ? t % duration : Math.min(duration, t);
  } else {
    t = 0;
  }

  let lo = 0;
  let hi = frames.length - 1;
  while (lo < hi - 1) {
    const mid = (lo + hi) >> 1;
    if (frames[mid]!.time <= t) lo = mid;
    else hi = mid;
  }

  const fA = frames[lo]!;
  const fB = frames[hi]!;
  const span = fB.time - fA.time;
  const alpha = span > 1e-5 ? Math.max(0, Math.min(1, (t - fA.time) / span)) : 0;

  const boneRotations: Record<string, [number, number, number, number]> = {};
  const qA = new Quaternion();
  const qB = new Quaternion();
  const qOut = new Quaternion();
  const rotKeys = new Set<string>([
    ...Object.keys(fA.boneRotations),
    ...Object.keys(fB.boneRotations),
  ]);
  for (const boneId of rotKeys) {
    const rA = fA.boneRotations[boneId];
    const rB = fB.boneRotations[boneId];
    if (rA && rB && alpha > 1e-4 && alpha < 1 - 1e-4) {
      qA.set(rA[0], rA[1], rA[2], rA[3]).normalize();
      qB.set(rB[0], rB[1], rB[2], rB[3]).normalize();
      if (qA.dot(qB) < 0) qB.set(-qB.x, -qB.y, -qB.z, -qB.w);
      qOut.slerpQuaternions(qA, qB, alpha).normalize();
      boneRotations[boneId] = [qOut.x, qOut.y, qOut.z, qOut.w];
    } else if (rA && (!rB || alpha <= 0.5)) {
      qA.set(rA[0], rA[1], rA[2], rA[3]).normalize();
      boneRotations[boneId] = [qA.x, qA.y, qA.z, qA.w];
    } else if (rB) {
      qB.set(rB[0], rB[1], rB[2], rB[3]).normalize();
      boneRotations[boneId] = [qB.x, qB.y, qB.z, qB.w];
    }
  }

  let bonePositions: Record<string, [number, number, number]> | undefined;
  if (fA.bonePositions || fB.bonePositions) {
    const posA = fA.bonePositions ?? {};
    const posB = fB.bonePositions ?? {};
    const posKeys = new Set<string>([...Object.keys(posA), ...Object.keys(posB)]);
    if (posKeys.size > 0) {
      bonePositions = {};
      for (const boneId of posKeys) {
        const pA = posA[boneId];
        const pB = posB[boneId];
        if (pA && pB) {
          bonePositions[boneId] = [
            pA[0] + (pB[0] - pA[0]) * alpha,
            pA[1] + (pB[1] - pA[1]) * alpha,
            pA[2] + (pB[2] - pA[2]) * alpha,
          ];
        } else if (pA) {
          bonePositions[boneId] = [pA[0], pA[1], pA[2]];
        } else if (pB) {
          bonePositions[boneId] = [pB[0], pB[1], pB[2]];
        }
      }
    }
  }

  const faceChannels = sampleMocapFaceChannelsAt(frames, t, loop);
  const coordinateSpace = fA.coordinateSpace ?? fB.coordinateSpace;

  return {
    time: t,
    boneRotations,
    ...(bonePositions ? { bonePositions } : {}),
    ...(Object.keys(faceChannels).length > 0 ? { faceChannels } : {}),
    ...(coordinateSpace ? { coordinateSpace } : {}),
  };
}

export interface MocapClipRecorderOptions {
  /** Target capture frame rate in Hz. Default `30`. */
  fps?: number;
  /** Optional hard duration cap in seconds. Default `60`. */
  maxDurationSeconds?: number;
}

/**
 * Samples real-time mocap bone orientations, optional root positions, and face channels
 * into portable `RecordedMocapFrame` arrays and Three.js `AnimationClip`s.
 */
export class MocapClipRecorder {
  private readonly minStep: number;
  private readonly maxDuration: number;
  private readonly frames: RecordedMocapFrame[] = [];
  private recording = false;
  private startTimestamp = -1;
  private lastSampleTime = -Infinity;

  constructor(options: MocapClipRecorderOptions = {}) {
    const fps = Number.isFinite(options.fps) ? Math.max(5, Math.min(120, options.fps ?? 30)) : 30;
    this.minStep = 1 / fps;
    this.maxDuration = Number.isFinite(options.maxDurationSeconds)
      ? Math.max(1, options.maxDurationSeconds ?? 60)
      : 60;
  }

  get isRecording(): boolean {
    return this.recording;
  }

  get frameCount(): number {
    return this.frames.length;
  }

  get duration(): number {
    return this.frames.length > 0 ? this.frames[this.frames.length - 1]!.time : 0;
  }

  start(): void {
    this.frames.length = 0;
    this.recording = true;
    this.startTimestamp = -1;
    this.lastSampleTime = -Infinity;
  }

  stop(): RecordedMocapFrame[] {
    this.recording = false;
    return this.getFrames();
  }

  reset(): void {
    this.frames.length = 0;
    this.recording = false;
    this.startTimestamp = -1;
    this.lastSampleTime = -Infinity;
  }

  getFrames(): RecordedMocapFrame[] {
    return this.frames.map((frame) => ({
      time: frame.time,
      boneRotations: { ...frame.boneRotations },
      ...(frame.bonePositions ? { bonePositions: { ...frame.bonePositions } } : {}),
      ...(frame.faceChannels ? { faceChannels: { ...frame.faceChannels } } : {}),
      ...(frame.coordinateSpace ? { coordinateSpace: frame.coordinateSpace } : {}),
    }));
  }

  /**
   * Appends a frame if recording is active and at least `1/fps` has elapsed.
   * Returns `true` when the frame is recorded.
   */
  pushFrame(
    timestampSeconds: number,
    boneRotations: Readonly<Record<string, [number, number, number, number]>>,
    faceChannels?: Readonly<Record<string, number>>,
    bonePositions?: Readonly<Record<string, [number, number, number]>>,
    coordinateSpace?: 'world-canonical' | 'legacy-local',
  ): boolean {
    if (!this.recording || !Number.isFinite(timestampSeconds)) return false;
    if (this.startTimestamp < 0) this.startTimestamp = timestampSeconds;

    const elapsed = Math.max(0, timestampSeconds - this.startTimestamp);
    if (elapsed > this.maxDuration) {
      this.recording = false;
      return false;
    }
    if (this.frames.length > 0 && elapsed - this.lastSampleTime < this.minStep * 0.85) {
      return false;
    }

    this.lastSampleTime = elapsed;
    const copiedRotations: Record<string, [number, number, number, number]> = {};
    for (const [boneId, quat] of Object.entries(boneRotations)) {
      copiedRotations[boneId] = [quat[0], quat[1], quat[2], quat[3]];
    }
    let copiedPositions: Record<string, [number, number, number]> | undefined;
    if (bonePositions && Object.keys(bonePositions).length > 0) {
      copiedPositions = {};
      for (const [boneId, pos] of Object.entries(bonePositions)) {
        copiedPositions[boneId] = [pos[0], pos[1], pos[2]];
      }
    }
    const frame: RecordedMocapFrame = {
      time: Number(elapsed.toFixed(4)),
      boneRotations: copiedRotations,
      ...(copiedPositions ? { bonePositions: copiedPositions } : {}),
      ...(coordinateSpace ? { coordinateSpace } : {}),
    };
    if (faceChannels && Object.keys(faceChannels).length > 0) {
      frame.faceChannels = { ...faceChannels };
    }
    this.frames.push(frame);
    return true;
  }

  /**
   * Builds a Three.js `AnimationClip` from the recorded frames.
   */
  toAnimationClip(options: BuildMocapClipOptions = {}): AnimationClip {
    return buildAnimationClipFromFrames(this.frames, options);
  }
}
