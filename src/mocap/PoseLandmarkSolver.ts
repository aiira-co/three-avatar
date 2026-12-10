import { Euler, Matrix4, Quaternion, Vector3 } from 'three';
import { ARKIT_CORE_EXPRESSION_CHANNELS } from '../format/constants.js';

export interface NormalizedLandmark {
  x: number;
  y: number;
  z: number;
  visibility?: number;
  /** Optional MediaPipe landmark presence confidence (`0..1`), used to reject border-cropped extrapolations. */
  presence?: number;
}

export interface MediaPipeBlendshapeCategory {
  categoryName: string;
  score: number;
}

export interface MocapCalibrationBaseline {
  shoulderSpan: number;
  hipCenter: [number, number, number];
  headPitchBiasRad: number;
  /** Optional standing 2D leg height in normalized image Y units (`[0..1]`) for jump/lateral root scaling. */
  legLength2d?: number;
  /** Optional standing floor Y in normalized image space (`[0..1]`, larger = lower in frame). */
  floorY2d?: number;
  /** Optional neutral hip X in normalized image space (`[0..1]`) for lateral root offset. */
  hipCenterX2d?: number;
}

export interface MocapRootHints {
  /** Hip center X in normalized image coordinates (`[0..1]`). */
  hipX2d: number;
  /** Lowest visible ankle/heel/toe Y in normalized image coordinates (`[0..1]`, larger = lower). */
  lowestFootY2d?: number;
  /** Estimated standing 2D leg length in normalized image Y units. */
  legLength2d?: number;
  /** Whether input landmarks were horizontally mirrored. */
  mirrored: boolean;
  /** Source frame aspect ratio (`width / height`). */
  aspectRatio: number;
}

export interface PoseSolveOptions {
  /** Flip horizontal X / swap left & right landmarks (selfie webcam preview). Default `true`. */
  mirrored?: boolean;
  /** Minimum landmark visibility score required to drive a bone. Default `0.35`. */
  minVisibility?: number;
  /** Minimum landmark presence score required when `presence` is provided. Default `0.35`. */
  minPresence?: number;
  /** Include upper-body hips/spine/head/arm solving. Default `true`. */
  applyBody?: boolean;
  /** Include leg/knee/foot solving when hips/knees/ankles are visible. Default `true`. */
  applyLegs?: boolean;
  /**
   * Source image aspect ratio (`width / height`), used to correct X/Y anisotropy when falling
   * back to normalized 2D `poseLandmarks` and when scaling lateral 2D hip translation. Default `1`.
   */
  aspectRatio?: number;
  /**
   * Optional metric 3D MediaPipe Pose `worldLandmarks` (hip-centered in meters,
   * `+X` right in camera space, `+Y` down, `+Z` away from camera).
   * When provided with length `>= 29`, 3D bone direction vectors are computed from
   * `worldLandmarks` while reading visibility/presence from `poseLandmarks`
   * (falling back to `worldLandmarks[i]`).
   */
  worldLandmarks?: readonly NormalizedLandmark[];
}

export interface HeadCropOptions {
  /** Minimum landmark visibility score required for head/shoulder anchors. Default `0.35`. */
  minVisibility?: number;
  /** Minimum landmark presence score required when `presence` is provided. Default `0.35`. */
  minPresence?: number;
  /** Fractional margin added around the estimated head size (`side = baseSize * (1 + padding)`). Default `0.5`. */
  padding?: number;
  /**
   * Skip cropping (`undefined` returned) when `sh / frameHeight >= maxHeightRatio`,
   * so close-up shots do not unnecessarily crop. Default `0.42`.
   */
  maxHeightRatio?: number;
}

export interface HeadCropRect {
  sx: number;
  sy: number;
  sw: number;
  sh: number;
}

export interface MocapSolvedPose {
  /**
   * World-canonical orientations `[x, y, z, w]` keyed by canonical humanoid bone IDs
   * (`hips`, `spine`, `spine2`, `neck`, `head`, `arm.upper/lower.*`, `leg.upper/lower.*`, `foot.*`).
   * Apply top-down via `applyMocapFrameToAvatar` / `buildAnimationClipFromFrames` using `MocapRigBindPose`.
   */
  boneRotations: Record<string, [number, number, number, number]>;
  /**
   * Optional root displacement `[dx, dy, dz]` in normalized leg-height units (`1.0 = avatar leg height`),
   * keyed by `'hips'`.
   */
  bonePositions?: Record<string, [number, number, number]>;
  /** Average visibility confidence across tracked core landmarks (`0..1`). */
  confidence: number;
  /** Coordinate convention of `boneRotations`. Always `'world-canonical'` for v2 solver output. */
  coordinateSpace: 'world-canonical';
  /** Optional transient 2D image-space cues used by offline `postProcessMocapFrames` for jump/lateral baseline. */
  rootHints?: MocapRootHints;
}

// MediaPipe Pose 33-point landmark indices
const LM_NOSE = 0;
const LM_LEFT_EAR = 7;
const LM_RIGHT_EAR = 8;
const LM_LEFT_SHOULDER = 11;
const LM_RIGHT_SHOULDER = 12;
const LM_LEFT_ELBOW = 13;
const LM_RIGHT_ELBOW = 14;
const LM_LEFT_WRIST = 15;
const LM_RIGHT_WRIST = 16;
const LM_LEFT_HIP = 23;
const LM_RIGHT_HIP = 24;
const LM_LEFT_KNEE = 25;
const LM_RIGHT_KNEE = 26;
const LM_LEFT_ANKLE = 27;
const LM_RIGHT_ANKLE = 28;
const LM_LEFT_HEEL = 29;
const LM_RIGHT_HEEL = 30;
const LM_LEFT_FOOT_INDEX = 31;
const LM_RIGHT_FOOT_INDEX = 32;

const WORLD_UP = new Vector3(0, 1, 0);
const WORLD_DOWN = new Vector3(0, -1, 0);
const WORLD_LEFT = new Vector3(1, 0, 0);
const WORLD_FWD = new Vector3(0, 0, 1);

// Precomputed inverse (transpose) canonical basis matrices for T-pose left/right arms:
//   Left arm:  e1=(+1,0,0), e3=(0,0,+1) [elbow crease fwd], e2=(0,-1,0) [upper x lower_fwd]
//   Right arm: e1=(-1,0,0), e3=(0,0,+1) [elbow crease fwd], e2=(0,+1,0) [upper x lower_fwd]
const CANON_ARM_LEFT_INV = new Matrix4().makeBasis(
  new Vector3(1, 0, 0),
  new Vector3(0, 0, 1),
  new Vector3(0, -1, 0),
).transpose();

const CANON_ARM_RIGHT_INV = new Matrix4().makeBasis(
  new Vector3(-1, 0, 0),
  new Vector3(0, 0, 1),
  new Vector3(0, 1, 0),
).transpose();

const VALID_ARKIT_CHANNEL_SET = new Set<string>(ARKIT_CORE_EXPRESSION_CHANNELS);

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value));
}

function smoothstep(edge0: number, edge1: number, x: number): number {
  const t = clamp((x - edge0) / Math.max(1e-6, edge1 - edge0), 0, 1);
  return t * t * (3 - 2 * t);
}

function quatToTuple(q: Quaternion): [number, number, number, number] {
  const n = q.clone().normalize();
  return [n.x, n.y, n.z, n.w];
}

function quatFromBasis(xAxis: Vector3, yAxis: Vector3, zAxis: Vector3): Quaternion {
  const m = new Matrix4().makeBasis(xAxis, yAxis, zAxis);
  return new Quaternion().setFromRotationMatrix(m).normalize();
}

function slerpShortest(a: Quaternion, b: Quaternion, t: number): Quaternion {
  const target = b.clone();
  if (a.dot(target) < 0) {
    target.set(-target.x, -target.y, -target.z, -target.w);
  }
  return a.clone().slerp(target, t).normalize();
}

function normalizeChannelAlias(rawName: string): string | undefined {
  if (VALID_ARKIT_CHANNEL_SET.has(rawName)) return rawName;
  // Convert MediaPipe suffix variants like `eyeBlink_L` -> `eyeBlinkLeft`
  if (rawName.endsWith('_L')) {
    const candidate = `${rawName.slice(0, -2)}Left`;
    if (VALID_ARKIT_CHANNEL_SET.has(candidate)) return candidate;
  }
  if (rawName.endsWith('_R')) {
    const candidate = `${rawName.slice(0, -2)}Right`;
    if (VALID_ARKIT_CHANNEL_SET.has(candidate)) return candidate;
  }
  return undefined;
}

/**
 * Maps MediaPipe FaceLandmarker `faceBlendshapes` categories into
 * `ARKIT_CORE_EXPRESSION_CHANNELS` weights (`0..1`), applying optional horizontal
 * left/right mirroring for selfie camera input.
 */
export function normalizeMediaPipeFaceBlendshapes(
  categories: readonly MediaPipeBlendshapeCategory[],
  options: { mirrored?: boolean; scale?: number } = {},
): Record<string, number> {
  const mirrored = options.mirrored ?? true;
  const scale = Number.isFinite(options.scale) ? Math.max(0.1, Math.min(2, options.scale ?? 1)) : 1;
  const out: Record<string, number> = {};

  for (const cat of categories) {
    let canonical = normalizeChannelAlias(cat.categoryName);
    if (!canonical) continue;
    if (mirrored) {
      if (canonical.endsWith('Left')) canonical = `${canonical.slice(0, -4)}Right`;
      else if (canonical.endsWith('Right')) canonical = `${canonical.slice(0, -5)}Left`;
    }
    const clamped = Math.max(0, Math.min(1, cat.score * scale));
    if (clamped > 0.005) {
      out[canonical] = clamped;
    }
  }
  return out;
}

function landmarkToWorldVec(lm: NormalizedLandmark, mirrored: boolean, aspectRatio = 1): Vector3 {
  // MediaPipe image space: x right [0..1], y down [0..1], z toward camera (negative), scaled like x.
  // Multiply x & z by aspectRatio (width/height) so 9:16 portrait or 16:9 landscape frames stay isotropic.
  const ar = Number.isFinite(aspectRatio) && aspectRatio > 0.05 ? aspectRatio : 1;
  const x = (mirrored ? -(lm.x - 0.5) : lm.x - 0.5) * ar;
  const y = -(lm.y - 0.5);
  const z = -lm.z * ar;
  return new Vector3(x, y, z);
}

function worldLandmarkToSolverVec(lm: NormalizedLandmark, mirrored: boolean): Vector3 {
  // MediaPipe Pose worldLandmarks are hip-centered metric 3D coordinates in meters:
  // +x viewer right (= subject anatomical left facing camera), +y down, +z away from camera.
  // Solver canonical space: +X character left, +Y up, +Z toward camera (character front).
  const x = mirrored ? -lm.x : lm.x;
  const y = -lm.y;
  const z = -lm.z;
  return new Vector3(x, y, z);
}

function isFiniteLandmark(lm: NormalizedLandmark | undefined): lm is NormalizedLandmark {
  return (
    lm !== undefined &&
    Number.isFinite(lm.x) &&
    Number.isFinite(lm.y) &&
    Number.isFinite(lm.z)
  );
}

/**
 * Estimates a square pixel-space head crop box from MediaPipe Pose landmarks
 * (nose, ears, shoulders) clamped to `[0, frameWidth] x [0, frameHeight]`.
 *
 * Returns `undefined` when required landmarks are missing/low-visibility/low-presence or
 * when the estimated head crop already occupies at least `maxHeightRatio` of `frameHeight`.
 */
export function computeHeadCropRect(
  poseLandmarks: readonly NormalizedLandmark[],
  frameWidth: number,
  frameHeight: number,
  options: HeadCropOptions = {},
): HeadCropRect | undefined {
  if (
    !Array.isArray(poseLandmarks) ||
    poseLandmarks.length === 0 ||
    !Number.isFinite(frameWidth) ||
    !Number.isFinite(frameHeight) ||
    frameWidth < 1 ||
    frameHeight < 1
  ) {
    return undefined;
  }

  const minVisibility = options.minVisibility ?? 0.35;
  const minPresence = options.minPresence ?? 0.35;
  const padding = Number.isFinite(options.padding) ? Math.max(0, Math.min(3, options.padding!)) : 0.5;
  const maxHeightRatio = Number.isFinite(options.maxHeightRatio)
    ? Math.max(0.05, Math.min(1, options.maxHeightRatio!))
    : 0.42;

  const nose = poseLandmarks[LM_NOSE];
  if (
    !nose ||
    !Number.isFinite(nose.x) ||
    !Number.isFinite(nose.y) ||
    (nose.visibility ?? 1) < minVisibility ||
    (nose.presence ?? 1) < minPresence ||
    nose.x < -0.1 ||
    nose.x > 1.1 ||
    nose.y < -0.1 ||
    nose.y > 1.1
  ) {
    return undefined;
  }

  const ok2d = (lm: NormalizedLandmark | undefined): lm is NormalizedLandmark =>
    lm !== undefined &&
    Number.isFinite(lm.x) &&
    Number.isFinite(lm.y) &&
    (lm.visibility ?? 1) >= minVisibility &&
    (lm.presence ?? 1) >= minPresence;

  const lEar = poseLandmarks[LM_LEFT_EAR];
  const rEar = poseLandmarks[LM_RIGHT_EAR];
  const lShoulder = poseLandmarks[LM_LEFT_SHOULDER];
  const rShoulder = poseLandmarks[LM_RIGHT_SHOULDER];

  const hasLEar = ok2d(lEar);
  const hasREar = ok2d(rEar);
  const hasLShoulder = ok2d(lShoulder);
  const hasRShoulder = ok2d(rShoulder);

  const noseX = nose.x * frameWidth;
  const noseY = nose.y * frameHeight;

  const sizeEstimates: number[] = [];
  if (hasLEar && hasREar) {
    const earSpanPx = Math.hypot((lEar.x - rEar.x) * frameWidth, (lEar.y - rEar.y) * frameHeight);
    if (earSpanPx > 1) {
      sizeEstimates.push(earSpanPx * 1.55);
    }
  }
  if (hasLShoulder && hasRShoulder) {
    const shoulderSpanPx = Math.hypot(
      (lShoulder.x - rShoulder.x) * frameWidth,
      (lShoulder.y - rShoulder.y) * frameHeight,
    );
    if (shoulderSpanPx > 1) {
      sizeEstimates.push(shoulderSpanPx * 0.65);
    }
    const shMidX = ((lShoulder.x + rShoulder.x) * 0.5) * frameWidth;
    const shMidY = ((lShoulder.y + rShoulder.y) * 0.5) * frameHeight;
    const noseToShoulderPx = Math.hypot(noseX - shMidX, noseY - shMidY);
    if (noseToShoulderPx > 1) {
      sizeEstimates.push(noseToShoulderPx * 1.25);
    }
  }
  if (sizeEstimates.length === 0 && (hasLEar || hasREar)) {
    const ear = (hasLEar ? lEar : rEar)!;
    const noseToEarPx = Math.hypot(noseX - ear.x * frameWidth, noseY - ear.y * frameHeight);
    if (noseToEarPx > 1) {
      sizeEstimates.push(noseToEarPx * 2.4);
    }
  }

  if (sizeEstimates.length === 0) {
    return undefined;
  }

  const baseHeadSize = Math.max(...sizeEstimates);
  if (!Number.isFinite(baseHeadSize) || baseHeadSize <= 1) {
    return undefined;
  }

  const maxDim = Math.floor(Math.min(frameWidth, frameHeight));
  const rawSide = baseHeadSize * (1 + padding);
  const side = Math.min(maxDim, Math.round(rawSide));
  if (side < 1 || side / frameHeight >= maxHeightRatio) {
    return undefined;
  }

  let cx = noseX;
  let cy = noseY;
  if (hasLEar && hasREar) {
    const earMidX = ((lEar.x + rEar.x) * 0.5) * frameWidth;
    const earMidY = ((lEar.y + rEar.y) * 0.5) * frameHeight;
    cx = (noseX + earMidX) * 0.5;
    cy = (noseY + earMidY) * 0.5;
  } else if (hasLEar || hasREar) {
    const ear = (hasLEar ? lEar : rEar)!;
    cx = (noseX + ear.x * frameWidth) * 0.5;
    cy = (noseY + ear.y * frameHeight) * 0.5;
  }

  const maxSx = Math.max(0, Math.floor(frameWidth) - side);
  const maxSy = Math.max(0, Math.floor(frameHeight) - side);
  const sx = Math.max(0, Math.min(maxSx, Math.round(cx - side * 0.5)));
  const sy = Math.max(0, Math.min(maxSy, Math.round(cy - side * 0.5)));

  return { sx, sy, sw: side, sh: side };
}

/**
 * Computes a shortest-arc rotation from `restDir` to `targetDir`, clamped to `maxAngleRad`.
 * Uses a fresh target `Quaternion` (avoiding Three.js `q.slerpQuaternions(id, q, t)` aliasing).
 */
export function clampedDeltaFromDirs(
  restDir: Vector3,
  targetDir: Vector3,
  maxAngleRad = Math.PI * 0.72,
): Quaternion {
  const lenSq = targetDir.lengthSq();
  if (lenSq < 1e-8) return new Quaternion();
  const targetNorm = targetDir.clone().divideScalar(Math.sqrt(lenSq));
  const q = new Quaternion().setFromUnitVectors(restDir, targetNorm);
  const halfAngle = Math.acos(clamp(q.w, -1, 1));
  const angle = halfAngle * 2;
  if (angle > maxAngleRad && angle > 1e-4) {
    const ratio = maxAngleRad / angle;
    return new Quaternion().slerp(q, ratio).normalize();
  }
  return q.normalize();
}

function safeSetFromUnitVectors(from: Vector3, to: Vector3, fallbackAxis: Vector3): Quaternion {
  const dot = clamp(from.dot(to), -1, 1);
  if (dot < -0.9995) {
    return new Quaternion().setFromAxisAngle(fallbackAxis, Math.PI);
  }
  return new Quaternion().setFromUnitVectors(from, to).normalize();
}

function solveArmPair(
  sideSign: 1 | -1,
  shoulderPos: Vector3,
  elbowPos: Vector3,
  wristPos: Vector3 | undefined,
  qChest: Quaternion,
): { upper: Quaternion; lower?: Quaternion } | undefined {
  const upperRaw = elbowPos.clone().sub(shoulderPos);
  if (upperRaw.lengthSq() < 1e-6) return undefined;
  const e1 = upperRaw.normalize();

  const chestLeft = WORLD_LEFT.clone().applyQuaternion(qChest);
  const chestUp = WORLD_UP.clone().applyQuaternion(qChest);
  const chestFwd = WORLD_FWD.clone().applyQuaternion(qChest);

  // Smooth anatomical fallback for the inside-of-elbow crease (e3) when the arm is straight:
  // horizontal forward-inward relative to chest so canonical T-pose projects to exact +chestFwd (0° twist),
  // arms-forward projects inward (-sideSign * chestLeft), and chestUp smoothly avoids the single collinear ray.
  const fallbackRef = chestFwd
    .clone()
    .multiplyScalar(0.95)
    .addScaledVector(chestLeft, -0.31 * sideSign)
    .normalize();
  const collinearBlend = smoothstep(0.8, 0.99, Math.abs(e1.dot(fallbackRef)));
  if (collinearBlend > 0) {
    fallbackRef.addScaledVector(chestUp, 0.4 * collinearBlend).normalize();
  }

  let fallbackE3 = fallbackRef.clone().addScaledVector(e1, -fallbackRef.dot(e1));
  if (fallbackE3.lengthSq() < 1e-4) {
    fallbackE3 = chestUp.clone().addScaledVector(e1, -chestUp.dot(e1));
  }
  if (fallbackE3.lengthSq() < 1e-4) {
    fallbackE3 = chestFwd.clone().addScaledVector(e1, -chestFwd.dot(e1));
  }
  fallbackE3.normalize();

  let lowerDir: Vector3 | undefined;
  let bendAngle = 0;
  let e3 = fallbackE3.clone();

  if (wristPos) {
    const lowerRaw = wristPos.clone().sub(elbowPos);
    if (lowerRaw.lengthSq() >= 1e-6) {
      lowerDir = lowerRaw.normalize();
      bendAngle = Math.acos(clamp(e1.dot(lowerDir), -1, 1));
      const perp = lowerDir.clone().addScaledVector(e1, -e1.dot(lowerDir));
      if (perp.lengthSq() >= 1e-6) {
        const actualE3 = perp.normalize();
        const bendWeight = smoothstep(0.15, 0.45, bendAngle);
        if (bendWeight > 0) {
          // Guard against antipodal lerp cancellation when actualE3 ~ -fallbackE3.
          if (fallbackE3.dot(actualE3) < -0.95) {
            const nudge = chestUp.clone().addScaledVector(e1, -chestUp.dot(e1));
            if (nudge.lengthSq() > 1e-4) {
              fallbackE3.addScaledVector(nudge.normalize(), 0.2).normalize();
            }
          }
          e3.copy(fallbackE3).lerp(actualE3, bendWeight);
          e3.addScaledVector(e1, -e3.dot(e1));
          if (e3.lengthSq() < 1e-6) e3.copy(actualE3);
          else e3.normalize();
        }
      }
    }
  }

  // Right-handed triad: (e1, e3, e2) where e2 = e1 x e3 (bend hinge axis: +theta bends e1 -> +e3).
  const e2 = new Vector3().crossVectors(e1, e3).normalize();
  e3.crossVectors(e2, e1).normalize();

  const posedMat = new Matrix4().makeBasis(e1, e3, e2);
  const canonInv = sideSign === 1 ? CANON_ARM_LEFT_INV : CANON_ARM_RIGHT_INV;
  const poseRotMat = posedMat.multiply(canonInv);
  const qUpper = new Quaternion().setFromRotationMatrix(poseRotMat).normalize();

  if (!lowerDir) {
    return { upper: qUpper };
  }

  // Forearm bends strictly around the shoulder-elbow-wrist hinge axis e2 (0°..150°).
  const cosBend = lowerDir.dot(e1);
  const sinBend = lowerDir.dot(e3);
  const clampedBend = clamp(Math.atan2(sinBend, cosBend), 0, 2.62);
  const qLower = new Quaternion()
    .setFromAxisAngle(e2, clampedBend)
    .multiply(qUpper)
    .normalize();

  return { upper: qUpper, lower: qLower };
}

function solveLegChain(
  hipPos: Vector3,
  kneePos: Vector3,
  anklePos: Vector3 | undefined,
  heelPos: Vector3 | undefined,
  toePos: Vector3 | undefined,
  qHips: Quaternion,
): { upper: Quaternion; lower?: Quaternion; foot?: Quaternion } | undefined {
  const thighRaw = kneePos.clone().sub(hipPos);
  if (thighRaw.lengthSq() < 1e-6) return undefined;
  const thighDir = thighRaw.normalize();
  const thighUp = thighDir.clone().negate();

  const pelvisDown = WORLD_DOWN.clone().applyQuaternion(qHips);
  const pelvisFwd = WORLD_FWD.clone().applyQuaternion(qHips);
  const pelvisLeft = WORLD_LEFT.clone().applyQuaternion(qHips);

  // Shortest-arc swing of pelvis forward onto thigh frame: naturally points kneecap +Y
  // during 90° forward kicks without collinearity singularities.
  const qSwing = safeSetFromUnitVectors(pelvisDown, thighDir, pelvisLeft);
  const refFwd = pelvisFwd.clone().applyQuaternion(qSwing);
  refFwd.addScaledVector(thighDir, -refFwd.dot(thighDir));
  if (refFwd.lengthSq() < 1e-6) {
    refFwd.copy(pelvisFwd).addScaledVector(thighDir, -pelvisFwd.dot(thighDir));
  }
  refFwd.normalize();

  let kneecapFwd = refFwd.clone();
  let shinDir: Vector3 | undefined;

  if (anklePos) {
    const shinRaw = anklePos.clone().sub(kneePos);
    if (shinRaw.lengthSq() >= 1e-6) {
      shinDir = shinRaw.normalize();
      const rawBendAngle = Math.acos(clamp(thighDir.dot(shinDir), -1, 1));
      const shinPerp = shinDir.clone().addScaledVector(thighDir, -shinDir.dot(thighDir));
      if (shinPerp.lengthSq() >= 1e-6) {
        // Anatomically, knee flexion bends shin BEHIND the kneecap (-kneecapFwd).
        // Only allow hip internal/external rotation when bend is genuinely backward (not hyperextension).
        const bendBehind = shinPerp.clone().negate().normalize();
        if (bendBehind.dot(refFwd) > 0.25) {
          const twistWeight = smoothstep(0.2, 0.5, rawBendAngle);
          const cross = new Vector3().crossVectors(refFwd, bendBehind);
          const twistAngle = Math.atan2(cross.dot(thighUp), clamp(refFwd.dot(bendBehind), -1, 1));
          const clampedTwist = clamp(twistAngle * twistWeight, -0.95, 0.95);
          kneecapFwd.copy(refFwd).applyAxisAngle(thighUp, clampedTwist).normalize();
        }
      }
    }
  }

  // Right-handed canonical leg basis (X=kneeAxis, Y=-thighDir, Z=kneecapFwd); at rest = Identity!
  // Positive rotation around kneeAxis swings thighDir (0,-1,0) backward toward -kneecapFwd (0,0,-1).
  const kneeAxis = new Vector3().crossVectors(kneecapFwd, thighDir).normalize();
  kneecapFwd.crossVectors(thighDir, kneeAxis).normalize();

  const qUpper = quatFromBasis(kneeAxis, thighUp, kneecapFwd);
  if (!shinDir) {
    return { upper: qUpper };
  }

  // Strictly anatomical 1-DOF knee hinge: 0°..155° backward flexion, zero forward hyperextension.
  const cosKnee = shinDir.dot(thighDir);
  const sinKnee = shinDir.dot(kneecapFwd.clone().negate());
  const kneeFlexion = clamp(Math.atan2(sinKnee, cosKnee), 0, 2.7);
  const qLower = new Quaternion()
    .setFromAxisAngle(kneeAxis, kneeFlexion)
    .multiply(qUpper)
    .normalize();

  let qFoot: Quaternion | undefined;
  if (heelPos && toePos) {
    const footRaw = toePos.clone().sub(heelPos);
    if (footRaw.lengthSq() >= 1e-6) {
      const footFwd = footRaw.normalize();
      const shinUp = WORLD_UP.clone().applyQuaternion(qLower);
      let fLeft = new Vector3().crossVectors(shinUp, footFwd);
      if (fLeft.lengthSq() < 1e-4) {
        fLeft = kneeAxis.clone().addScaledVector(footFwd, -kneeAxis.dot(footFwd));
      }
      if (fLeft.lengthSq() >= 1e-6) {
        fLeft.normalize();
        const fUp = new Vector3().crossVectors(footFwd, fLeft).normalize();
        const qFootRaw = quatFromBasis(fLeft, fUp, footFwd);
        // Clamp ankle relative to shin within anatomical ROM to prevent toe-noise flips.
        const qRel = qLower.clone().invert().multiply(qFootRaw).normalize();
        const eRel = new Euler().setFromQuaternion(qRel, 'YXZ');
        const clampedRel = new Quaternion().setFromEuler(
          new Euler(
            clamp(eRel.x, -0.85, 0.95),
            clamp(eRel.y, -0.55, 0.55),
            clamp(eRel.z, -0.45, 0.45),
            'YXZ',
          ),
        );
        qFoot = qLower.clone().multiply(clampedRel).normalize();
      }
    }
  }

  return { upper: qUpper, lower: qLower, foot: qFoot };
}

/**
 * Captures a neutral calibration baseline from the user's standing rest pose landmarks.
 */
export function calibratePoseBaseline(
  poseLandmarks: readonly NormalizedLandmark[],
  mirrored = true,
  worldLandmarks?: readonly NormalizedLandmark[],
): MocapCalibrationBaseline | undefined {
  const useWorld = Array.isArray(worldLandmarks) && worldLandmarks.length >= 29;
  const src = useWorld ? worldLandmarks : poseLandmarks;
  const toVec = useWorld
    ? (lm: NormalizedLandmark) => worldLandmarkToSolverVec(lm, mirrored)
    : (lm: NormalizedLandmark) => landmarkToWorldVec(lm, mirrored, 1);

  const lSh = src[LM_LEFT_SHOULDER];
  const rSh = src[LM_RIGHT_SHOULDER];
  const lHip = src[LM_LEFT_HIP];
  const rHip = src[LM_RIGHT_HIP];
  if (!isFiniteLandmark(lSh) || !isFiniteLandmark(rSh) || !isFiniteLandmark(lHip) || !isFiniteLandmark(rHip)) {
    return undefined;
  }

  const pLSh = toVec(lSh);
  const pRSh = toVec(rSh);
  const pHip = toVec(lHip).add(toVec(rHip)).multiplyScalar(0.5);

  const lEar = src[LM_LEFT_EAR];
  const rEar = src[LM_RIGHT_EAR];
  const nose = src[LM_NOSE];
  let headPitchBiasRad = 0;
  if (isFiniteLandmark(lEar) && isFiniteLandmark(rEar) && isFiniteLandmark(nose)) {
    const pLEar = toVec(lEar);
    const pREar = toVec(rEar);
    const earMid = pLEar.clone().add(pREar).multiplyScalar(0.5);
    const nosePos = toVec(nose);
    const earSpan = Math.max(0.04, pLEar.distanceTo(pREar));
    headPitchBiasRad = Math.atan2(
      nosePos.y - earMid.y,
      Math.max(0.04, Math.hypot(nosePos.z - earMid.z, earSpan * 0.4)),
    );
  }

  // Optional 2D image-space standing anchors for airborne jump & lateral root scaling.
  let legLength2d: number | undefined;
  let floorY2d: number | undefined;
  let hipCenterX2d: number | undefined;
  const p2dLHip = poseLandmarks[LM_LEFT_HIP];
  const p2dRHip = poseLandmarks[LM_RIGHT_HIP];
  if (isFiniteLandmark(p2dLHip) && isFiniteLandmark(p2dRHip)) {
    const hipY2d = (p2dLHip.y + p2dRHip.y) * 0.5;
    hipCenterX2d = (p2dLHip.x + p2dRHip.x) * 0.5;
    const footYs: number[] = [];
    for (const idx of [LM_LEFT_ANKLE, LM_RIGHT_ANKLE, LM_LEFT_HEEL, LM_RIGHT_HEEL, LM_LEFT_FOOT_INDEX, LM_RIGHT_FOOT_INDEX]) {
      const lm = poseLandmarks[idx];
      if (isFiniteLandmark(lm) && (lm.visibility ?? 1) >= 0.35 && (lm.presence ?? 1) >= 0.35) {
        footYs.push(lm.y);
      }
    }
    if (footYs.length > 0) {
      floorY2d = Math.max(...footYs);
      const span = floorY2d - hipY2d;
      if (span > 0.05) legLength2d = span;
    }
  }

  return {
    shoulderSpan: Math.max(0.05, pLSh.distanceTo(pRSh)),
    hipCenter: [pHip.x, pHip.y, pHip.z],
    headPitchBiasRad,
    ...(legLength2d !== undefined ? { legLength2d } : {}),
    ...(floorY2d !== undefined ? { floorY2d } : {}),
    ...(hipCenterX2d !== undefined ? { hipCenterX2d } : {}),
  };
}

/**
 * Solves 33 MediaPipe BlazePose landmarks into world-canonical bone orientations (`boneRotations`)
 * and normalized root hips displacement (`bonePositions['hips']`), keyed by canonical humanoid
 * bone IDs (`hips`, `spine`, `spine2`, `neck`, `head`, `arm.*`, `leg.*`, `foot.*`).
 *
 * When `options.worldLandmarks` is provided (`length >= 29`), metric 3D bone vectors are computed
 * from `worldLandmarks` while visibility/presence gating reads `poseLandmarks` first and falls
 * back to `worldLandmarks`.
 */
export function solvePoseLandmarksToRig(
  poseLandmarks: readonly NormalizedLandmark[],
  options: PoseSolveOptions = {},
  calibration?: MocapCalibrationBaseline,
): MocapSolvedPose {
  const mirrored = options.mirrored ?? true;
  const minVisibility = options.minVisibility ?? 0.35;
  const minPresence = options.minPresence ?? 0.35;
  const applyBody = options.applyBody ?? true;
  const applyLegs = options.applyLegs ?? true;
  const aspectRatio = Number.isFinite(options.aspectRatio) && (options.aspectRatio ?? 0) > 0.05
    ? options.aspectRatio!
    : 1;
  const worldLandmarks = options.worldLandmarks;
  const useWorld = Array.isArray(worldLandmarks) && worldLandmarks.length >= 29;

  const boneRotations: Record<string, [number, number, number, number]> = {};
  if (!applyBody && !applyLegs) {
    return { boneRotations, confidence: 0, coordinateSpace: 'world-canonical' };
  }

  const hasLandmark = (idx: number): boolean => {
    const geomLm = useWorld ? worldLandmarks[idx] : poseLandmarks[idx];
    if (!isFiniteLandmark(geomLm)) return false;
    const poseLm = poseLandmarks[idx];
    const vis = poseLm?.visibility ?? geomLm.visibility ?? 1;
    if (vis < minVisibility) return false;
    const pres = poseLm?.presence ?? geomLm.presence ?? 1;
    return pres >= minPresence;
  };

  const posAt = (idx: number): Vector3 => {
    if (useWorld) {
      return worldLandmarkToSolverVec(worldLandmarks[idx]!, mirrored);
    }
    return landmarkToWorldVec(poseLandmarks[idx]!, mirrored, aspectRatio);
  };

  const trackedScores: number[] = [];
  for (const idx of [LM_NOSE, LM_LEFT_SHOULDER, LM_RIGHT_SHOULDER, LM_LEFT_ELBOW, LM_RIGHT_ELBOW]) {
    const poseLm = poseLandmarks[idx];
    const worldLm = useWorld ? worldLandmarks[idx] : undefined;
    if (poseLm || worldLm) {
      const vis = poseLm?.visibility ?? worldLm?.visibility ?? 1;
      const pres = poseLm?.presence ?? worldLm?.presence ?? 1;
      trackedScores.push(Math.min(vis, pres));
    }
  }
  const confidence =
    trackedScores.length > 0
      ? trackedScores.reduce((sum, v) => sum + v, 0) / trackedScores.length
      : 0;

  if (!hasLandmark(LM_LEFT_SHOULDER) || !hasLandmark(LM_RIGHT_SHOULDER)) {
    return { boneRotations, confidence, coordinateSpace: 'world-canonical' };
  }

  // When selfie-mirrored, viewer-left corresponds to the swapped anatomical side.
  const leftShoulderPos = posAt(mirrored ? LM_RIGHT_SHOULDER : LM_LEFT_SHOULDER);
  const rightShoulderPos = posAt(mirrored ? LM_LEFT_SHOULDER : LM_RIGHT_SHOULDER);
  const shoulderMid = leftShoulderPos.clone().add(rightShoulderPos).multiplyScalar(0.5);
  const shoulderVec = leftShoulderPos.clone().sub(rightShoulderPos);

  const hasHips = hasLandmark(LM_LEFT_HIP) && hasLandmark(LM_RIGHT_HIP);
  let qHips = new Quaternion();
  let qSpine = new Quaternion();
  let qChest = new Quaternion();
  let hipMid: Vector3 | undefined;

  if (hasHips) {
    const leftHipPos = posAt(mirrored ? LM_RIGHT_HIP : LM_LEFT_HIP);
    const rightHipPos = posAt(mirrored ? LM_LEFT_HIP : LM_RIGHT_HIP);
    hipMid = leftHipPos.clone().add(rightHipPos).multiplyScalar(0.5);
    const hipVec = leftHipPos.clone().sub(rightHipPos);
    const torsoRaw = shoulderMid.clone().sub(hipMid);
    const torsoUp = torsoRaw.lengthSq() > 1e-6 ? torsoRaw.normalize() : WORLD_UP.clone();

    // Pelvis basis: exact hip yaw & lateral roll + gentle 35% of torso tilt into crouches/leans.
    const pelvisLeftRaw = hipVec.lengthSq() > 1e-6 ? hipVec.clone().normalize() : shoulderVec.clone().normalize();
    const pelvisUpRef = WORLD_UP.clone().lerp(torsoUp, 0.35).normalize();
    let pelvisFwd = new Vector3().crossVectors(pelvisLeftRaw, pelvisUpRef);
    if (pelvisFwd.lengthSq() < 1e-4) {
      pelvisFwd = WORLD_FWD.clone().addScaledVector(pelvisLeftRaw, -WORLD_FWD.dot(pelvisLeftRaw));
    }
    if (pelvisFwd.lengthSq() >= 1e-6) {
      pelvisFwd.normalize();
      const pelvisUp = new Vector3().crossVectors(pelvisFwd, pelvisLeftRaw).normalize();
      const pelvisLeft = new Vector3().crossVectors(pelvisUp, pelvisFwd).normalize();
      qHips = quatFromBasis(pelvisLeft, pelvisUp, pelvisFwd);
    }

    // Chest basis: exact torso lean (pitch/roll) + full 360° shoulder yaw (no ±37° floor clamp).
    const chestLeftRaw = shoulderVec.lengthSq() > 1e-6 ? shoulderVec.clone().normalize() : WORLD_LEFT.clone();
    let chestFwd = new Vector3().crossVectors(chestLeftRaw, torsoUp);
    if (chestFwd.lengthSq() < 1e-4) {
      chestFwd = WORLD_FWD.clone().applyQuaternion(qHips);
      chestFwd.addScaledVector(torsoUp, -chestFwd.dot(torsoUp));
    }
    if (chestFwd.lengthSq() >= 1e-6) {
      chestFwd.normalize();
      const chestLeft = new Vector3().crossVectors(torsoUp, chestFwd).normalize();
      qChest = quatFromBasis(chestLeft, torsoUp, chestFwd);
    }

    qSpine = slerpShortest(qHips, qChest, 0.5);
  } else if (shoulderVec.lengthSq() > 1e-6) {
    // Upper-body-only fallback (e.g., seated webcam closeup without visible hips).
    const chestLeftRaw = shoulderVec.clone().normalize();
    let chestFwd = new Vector3().crossVectors(chestLeftRaw, WORLD_UP);
    if (chestFwd.lengthSq() < 1e-4) {
      chestFwd = WORLD_FWD.clone().addScaledVector(chestLeftRaw, -WORLD_FWD.dot(chestLeftRaw));
    }
    if (chestFwd.lengthSq() >= 1e-6) {
      chestFwd.normalize();
      const chestUp = new Vector3().crossVectors(chestFwd, chestLeftRaw).normalize();
      const chestLeft = new Vector3().crossVectors(chestUp, chestFwd).normalize();
      qChest = quatFromBasis(chestLeft, chestUp, chestFwd);
      qSpine = slerpShortest(qHips, qChest, 0.45);
    }
  }

  let bonePositions: Record<string, [number, number, number]> | undefined;
  let rootHints: MocapRootHints | undefined;

  if (applyBody) {
    boneRotations['hips'] = quatToTuple(qHips);
    boneRotations['spine'] = quatToTuple(qSpine);
    boneRotations['spine2'] = quatToTuple(qChest);

    // Head & Neck: solved in Q_chest-local space, anatomically clamped, split 35% neck / 65% head (= 1.0x total).
    if (hasLandmark(LM_NOSE) && hasLandmark(LM_LEFT_EAR) && hasLandmark(LM_RIGHT_EAR)) {
      const leftEar = posAt(mirrored ? LM_RIGHT_EAR : LM_LEFT_EAR);
      const rightEar = posAt(mirrored ? LM_LEFT_EAR : LM_RIGHT_EAR);
      const earMid = leftEar.clone().add(rightEar).multiplyScalar(0.5);
      const nosePos = posAt(LM_NOSE);

      const invChest = qChest.clone().invert();
      const earVecLocal = leftEar.clone().sub(rightEar).applyQuaternion(invChest);
      const noseLocal = nosePos.clone().sub(earMid).applyQuaternion(invChest);
      const earSpan = earVecLocal.length();

      if (earSpan > 1e-4) {
        // Full 3D ear yaw + nose lateral yaw in chest-local frame (no world-X floor singularity).
        const earYaw = Math.atan2(-earVecLocal.z, earVecLocal.x);
        const noseYaw = Math.atan2(noseLocal.x, Math.max(0.04, earSpan * 0.5));
        const rawYaw = Math.abs(earYaw) > 0.05 ? 0.5 * earYaw + 0.5 * noseYaw : noseYaw;
        const headYaw = clamp(rawYaw, -1.1, 1.1);

        const fwdDist = Math.max(0.04, Math.hypot(noseLocal.z, earSpan * 0.4));
        const rawPitch = Math.atan2(noseLocal.y, fwdDist);
        const headPitch = clamp((rawPitch - (calibration?.headPitchBiasRad ?? 0)) * 0.9, -0.7, 0.7);

        // Use hypot(x, z) so headRoll never explodes at oblique or back-turned angles.
        const headRoll = clamp(
          Math.atan2(earVecLocal.y, Math.max(0.04, Math.hypot(earVecLocal.x, earVecLocal.z))),
          -0.55,
          0.55,
        );

        const qHeadRel = new Quaternion().setFromEuler(new Euler(-headPitch, headYaw, headRoll, 'YXZ')).normalize();
        const qNeck = qChest.clone().multiply(slerpShortest(new Quaternion(), qHeadRel, 0.35)).normalize();
        const qHead = qChest.clone().multiply(qHeadRel).normalize();
        boneRotations['neck'] = quatToTuple(qNeck);
        boneRotations['head'] = quatToTuple(qHead);
      }
    }

    // Left arm (shoulder-elbow-wrist triangle plane with humeral twist & hinge forearm)
    const lElbowIdx = mirrored ? LM_RIGHT_ELBOW : LM_LEFT_ELBOW;
    const lWristIdx = mirrored ? LM_RIGHT_WRIST : LM_LEFT_WRIST;
    if (hasLandmark(lElbowIdx)) {
      const lArm = solveArmPair(
        1,
        leftShoulderPos,
        posAt(lElbowIdx),
        hasLandmark(lWristIdx) ? posAt(lWristIdx) : undefined,
        qChest,
      );
      if (lArm) {
        boneRotations['arm.upper.left'] = quatToTuple(lArm.upper);
        if (lArm.lower) boneRotations['arm.lower.left'] = quatToTuple(lArm.lower);
      }
    }

    // Right arm
    const rElbowIdx = mirrored ? LM_LEFT_ELBOW : LM_RIGHT_ELBOW;
    const rWristIdx = mirrored ? LM_LEFT_WRIST : LM_RIGHT_WRIST;
    if (hasLandmark(rElbowIdx)) {
      const rArm = solveArmPair(
        -1,
        rightShoulderPos,
        posAt(rElbowIdx),
        hasLandmark(rWristIdx) ? posAt(rWristIdx) : undefined,
        qChest,
      );
      if (rArm) {
        boneRotations['arm.upper.right'] = quatToTuple(rArm.upper);
        if (rArm.lower) boneRotations['arm.lower.right'] = quatToTuple(rArm.lower);
      }
    }
  }

  if (applyLegs && hasHips) {
    const leftHipPos = posAt(mirrored ? LM_RIGHT_HIP : LM_LEFT_HIP);
    const rightHipPos = posAt(mirrored ? LM_LEFT_HIP : LM_RIGHT_HIP);

    const lKneeIdx = mirrored ? LM_RIGHT_KNEE : LM_LEFT_KNEE;
    const lAnkleIdx = mirrored ? LM_RIGHT_ANKLE : LM_LEFT_ANKLE;
    const lHeelIdx = mirrored ? LM_RIGHT_HEEL : LM_LEFT_HEEL;
    const lToeIdx = mirrored ? LM_RIGHT_FOOT_INDEX : LM_LEFT_FOOT_INDEX;

    const legLengthSamples: number[] = [];
    const ankleYSamples: number[] = [];

    if (hasLandmark(lKneeIdx)) {
      const lKnee = posAt(lKneeIdx);
      const lAnkle = hasLandmark(lAnkleIdx) ? posAt(lAnkleIdx) : undefined;
      const lHeel = hasLandmark(lHeelIdx) ? posAt(lHeelIdx) : undefined;
      const lToe = hasLandmark(lToeIdx) ? posAt(lToeIdx) : undefined;
      const lLeg = solveLegChain(leftHipPos, lKnee, lAnkle, lHeel, lToe, qHips);
      if (lLeg) {
        boneRotations['leg.upper.left'] = quatToTuple(lLeg.upper);
        if (lLeg.lower) boneRotations['leg.lower.left'] = quatToTuple(lLeg.lower);
        if (lLeg.foot) boneRotations['foot.left'] = quatToTuple(lLeg.foot);
      }
      if (lAnkle) {
        const len = leftHipPos.distanceTo(lKnee) + lKnee.distanceTo(lAnkle);
        if (len > 0.05) legLengthSamples.push(len);
        ankleYSamples.push(lAnkle.y);
      }
    }

    const rKneeIdx = mirrored ? LM_LEFT_KNEE : LM_RIGHT_KNEE;
    const rAnkleIdx = mirrored ? LM_LEFT_ANKLE : LM_RIGHT_ANKLE;
    const rHeelIdx = mirrored ? LM_LEFT_HEEL : LM_RIGHT_HEEL;
    const rToeIdx = mirrored ? LM_LEFT_FOOT_INDEX : LM_RIGHT_FOOT_INDEX;

    if (hasLandmark(rKneeIdx)) {
      const rKnee = posAt(rKneeIdx);
      const rAnkle = hasLandmark(rAnkleIdx) ? posAt(rAnkleIdx) : undefined;
      const rHeel = hasLandmark(rHeelIdx) ? posAt(rHeelIdx) : undefined;
      const rToe = hasLandmark(rToeIdx) ? posAt(rToeIdx) : undefined;
      const rLeg = solveLegChain(rightHipPos, rKnee, rAnkle, rHeel, rToe, qHips);
      if (rLeg) {
        boneRotations['leg.upper.right'] = quatToTuple(rLeg.upper);
        if (rLeg.lower) boneRotations['leg.lower.right'] = quatToTuple(rLeg.lower);
        if (rLeg.foot) boneRotations['foot.right'] = quatToTuple(rLeg.foot);
      }
      if (rAnkle) {
        const len = rightHipPos.distanceTo(rKnee) + rKnee.distanceTo(rAnkle);
        if (len > 0.05) legLengthSamples.push(len);
        ankleYSamples.push(rAnkle.y);
      }
    }

    // Root hips vertical squat compression & 2D jump/lateral root position cues.
    if (hipMid) {
      let dy = 0;
      let dx = 0;
      const dz = 0;

      if (ankleYSamples.length > 0 && legLengthSamples.length > 0) {
        const meanLegLen = legLengthSamples.reduce((s, v) => s + v, 0) / legLengthSamples.length;
        const lowestAnkleY = Math.min(...ankleYSamples);
        const hipAboveAnkle = Math.max(meanLegLen * 0.25, hipMid.y - lowestAnkleY);
        // Standing straight: hipAboveAnkle == meanLegLen => squatDy = 0.
        // Deep crouch/squat: hipAboveAnkle < meanLegLen => squatDy < 0 (drops pelvis cleanly to floor).
        // Never positive from leg-length comparison alone; positive lift comes from 2D jumpLift.
        dy = clamp((hipAboveAnkle - meanLegLen) / meanLegLen, -0.65, 0);
      }

      // Extract normalized 2D image-space hints for airborne jumps & lateral lunges.
      const p2dLHip = poseLandmarks[LM_LEFT_HIP];
      const p2dRHip = poseLandmarks[LM_RIGHT_HIP];
      if (
        isFiniteLandmark(p2dLHip)
        && isFiniteLandmark(p2dRHip)
        && p2dLHip.x >= -0.5 && p2dLHip.x <= 1.5
        && p2dRHip.x >= -0.5 && p2dRHip.x <= 1.5
      ) {
        const hipX2d = (p2dLHip.x + p2dRHip.x) * 0.5;
        const hipY2d = (p2dLHip.y + p2dRHip.y) * 0.5;

        const foot2dYs: number[] = [];
        for (const idx of [LM_LEFT_ANKLE, LM_RIGHT_ANKLE, LM_LEFT_HEEL, LM_RIGHT_HEEL, LM_LEFT_FOOT_INDEX, LM_RIGHT_FOOT_INDEX]) {
          const lm = poseLandmarks[idx];
          if (
            isFiniteLandmark(lm)
            && (lm.visibility ?? 1) >= minVisibility
            && (lm.presence ?? 1) >= minPresence
            && lm.y >= -0.25 && lm.y <= 1.25
          ) {
            foot2dYs.push(lm.y);
          }
        }
        const lowestFootY2d = foot2dYs.length > 0 ? Math.max(...foot2dYs) : undefined;

        // Estimate 2D anatomical leg length from visible hip->knee + knee->ankle segments (in image Y units).
        const leg2dSamples: number[] = [];
        const addLeg2d = (hIdx: number, kIdx: number, aIdx: number) => {
          const h = poseLandmarks[hIdx];
          const k = poseLandmarks[kIdx];
          const a = poseLandmarks[aIdx];
          if (
            isFiniteLandmark(h) && isFiniteLandmark(k) && isFiniteLandmark(a)
            && (k.visibility ?? 1) >= minVisibility && (k.presence ?? 1) >= minPresence
            && (a.visibility ?? 1) >= minVisibility && (a.presence ?? 1) >= minPresence
          ) {
            const len = Math.hypot((k.x - h.x) * aspectRatio, k.y - h.y)
              + Math.hypot((a.x - k.x) * aspectRatio, a.y - k.y);
            if (len > 0.05) leg2dSamples.push(len);
          }
        };
        addLeg2d(LM_LEFT_HIP, LM_LEFT_KNEE, LM_LEFT_ANKLE);
        addLeg2d(LM_RIGHT_HIP, LM_RIGHT_KNEE, LM_RIGHT_ANKLE);
        const legLength2d = leg2dSamples.length > 0
          ? leg2dSamples.reduce((s, v) => s + v, 0) / leg2dSamples.length
          : (lowestFootY2d !== undefined && lowestFootY2d - hipY2d > 0.05 ? lowestFootY2d - hipY2d : undefined);

        rootHints = {
          hipX2d,
          ...(lowestFootY2d !== undefined ? { lowestFootY2d } : {}),
          ...(legLength2d !== undefined ? { legLength2d } : {}),
          mirrored,
          aspectRatio,
        };

        if (calibration?.legLength2d && calibration.legLength2d > 0.05) {
          const refLeg = calibration.legLength2d;
          if (calibration.floorY2d !== undefined && lowestFootY2d !== undefined) {
            const rawLift = (calibration.floorY2d - lowestFootY2d) / refLeg;
            const jumpLift = rawLift > 0.04 ? rawLift - 0.04 : 0;
            dy = clamp(dy + jumpLift, -0.65, 0.9);
          }
          if (calibration.hipCenterX2d !== undefined) {
            const sign = mirrored ? -1 : 1;
            dx = clamp(sign * ((hipX2d - calibration.hipCenterX2d) * aspectRatio) / refLeg, -1.5, 1.5);
          }
        }
      }

      bonePositions = { hips: [dx, dy, dz] };
    }
  }

  return {
    boneRotations,
    ...(bonePositions ? { bonePositions } : {}),
    confidence,
    coordinateSpace: 'world-canonical',
    ...(rootHints ? { rootHints } : {}),
  };
}
