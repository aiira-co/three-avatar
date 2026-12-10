import { Quaternion } from 'three';
import type { RecordedMocapFrame } from './MocapClipRecorder.js';

export interface PostProcessMocapOptions {
  /** Expected sample rate in Hz (used if timestamps are degenerate). Default inferred from frames or `30`. */
  fps?: number;
  /** Smoothing intensity `0..1` (`0` = no smoothing, `1` = heavy zero-phase smoothing). Default `0.45`. */
  smoothing?: number;
  /**
   * Maximum angular speed (rad/s) before a 1-2 frame spike that immediately reverts is
   * flagged as an outlier (e.g., MediaPipe L/R swap). Default `18` (~1030 deg/s).
   */
  maxAngularSpeedRadPerSec?: number;
  /** Maximum occlusion gap duration (seconds) to bridge via SLERP/LERP interpolation. Default `0.25`. */
  maxGapSeconds?: number;
  /**
   * Compute automatic clip-wide / rolling floor & lateral X baseline from transient
   * `frame.rootHints` when present, adding airborne jump lift and lateral lunge offset
   * into `bonePositions['hips']`. Default `true`.
   */
  enableRootBaseline?: boolean;
}

function clamp(v: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, v));
}

function percentile(values: readonly number[], p: number): number {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const idx = clamp(p, 0, 1) * (sorted.length - 1);
  const lo = Math.floor(idx);
  const hi = Math.ceil(idx);
  if (lo === hi) return sorted[lo]!;
  return sorted[lo]! + (sorted[hi]! - sorted[lo]!) * (idx - lo);
}

function slerpShortest(a: Quaternion, b: Quaternion, t: number): Quaternion {
  const target = b.clone();
  if (a.dot(target) < 0) {
    target.set(-target.x, -target.y, -target.z, -target.w);
  }
  return a.clone().slerp(target, t).normalize();
}

function tupleToQuat(t: readonly [number, number, number, number]): Quaternion {
  return new Quaternion(t[0], t[1], t[2], t[3]).normalize();
}

function quatToTuple(q: Quaternion): [number, number, number, number] {
  const n = q.clone().normalize();
  return [n.x, n.y, n.z, n.w];
}

function inferFps(frames: readonly RecordedMocapFrame[], fallback = 30): number {
  if (frames.length < 2) return fallback;
  const dts: number[] = [];
  for (let i = 1; i < frames.length; i++) {
    const dt = frames[i]!.time - frames[i - 1]!.time;
    if (Number.isFinite(dt) && dt > 1e-4) dts.push(dt);
  }
  if (dts.length === 0) return fallback;
  const medDt = percentile(dts, 0.5);
  return medDt > 1e-4 ? clamp(1 / medDt, 5, 120) : fallback;
}

/**
 * Offline trajectory cleaner for extracted video mocap frames:
 * 1. Derives rolling floor & lateral baselines from transient `rootHints` (airborne jumps + lunges).
 * 2. Rejects 1-2 frame angular/position outlier spikes (e.g., MediaPipe L/R swaps / blur glitches).
 * 3. Bridges short occlusion gaps (`<= maxGapSeconds`) via shortest-arc SLERP / LERP while leaving
 *    long occlusions cleanly omitted.
 * 4. Applies zero-phase forward-backward smoothing (eliminating jitter with zero causal lag).
 * 5. Enforces quaternion hemisphere continuity (`q[i-1] · q[i] >= 0`) and strips `rootHints`.
 */
export function postProcessMocapFrames(
  frames: readonly RecordedMocapFrame[],
  options: PostProcessMocapOptions = {},
): RecordedMocapFrame[] {
  if (frames.length === 0) return [];

  const fps = Number.isFinite(options.fps) && (options.fps ?? 0) > 0
    ? options.fps!
    : inferFps(frames, 30);
  const smoothing = clamp(options.smoothing ?? 0.45, 0, 1);
  const maxAngularSpeed = Math.max(4, options.maxAngularSpeedRadPerSec ?? 18);
  const maxGapSeconds = Math.max(0, options.maxGapSeconds ?? 0.25);
  const enableRootBaseline = options.enableRootBaseline ?? true;

  // Deep-copy frames into mutable working structures (stripping rootHints on output).
  const work: {
    time: number;
    coordinateSpace?: 'world-canonical' | 'legacy-local';
    boneRotations: Map<string, Quaternion>;
    bonePositions: Map<string, [number, number, number]>;
    faceChannels: Map<string, number>;
  }[] = frames.map((f) => {
    const boneRotations = new Map<string, Quaternion>();
    for (const [id, t] of Object.entries(f.boneRotations)) {
      boneRotations.set(id, tupleToQuat(t));
    }
    const bonePositions = new Map<string, [number, number, number]>();
    if (f.bonePositions) {
      for (const [id, p] of Object.entries(f.bonePositions)) {
        bonePositions.set(id, [p[0], p[1], p[2]]);
      }
    }
    const faceChannels = new Map<string, number>();
    if (f.faceChannels) {
      for (const [ch, val] of Object.entries(f.faceChannels)) {
        if (Number.isFinite(val)) faceChannels.set(ch, val);
      }
    }
    return {
      time: f.time,
      coordinateSpace: f.coordinateSpace,
      boneRotations,
      bonePositions,
      faceChannels,
    };
  });

  // ── Stage 0: Rolling floor & lateral X root baseline from transient rootHints ──
  if (enableRootBaseline) {
    const allHipX: number[] = [];
    const allLegLen: number[] = [];
    for (const f of frames) {
      if (!f.rootHints) continue;
      if (Number.isFinite(f.rootHints.hipX2d)) allHipX.push(f.rootHints.hipX2d);
      if (Number.isFinite(f.rootHints.legLength2d) && (f.rootHints.legLength2d ?? 0) > 0.05) {
        allLegLen.push(f.rootHints.legLength2d!);
      }
    }
    if (allHipX.length > 0 && allLegLen.length > 0) {
      const centerX = percentile(allHipX, 0.5);
      const globalMedLeg = percentile(allLegLen, 0.5);
      const halfWindowSec = 1.25; // 2.5s rolling window tracks perspective depth shifts while preserving jumps

      for (let i = 0; i < frames.length; i++) {
        const hint = frames[i]!.rootHints;
        if (!hint) continue;
        const t = frames[i]!.time;

        const windowFootYs: number[] = [];
        const windowLegs: number[] = [];
        for (let j = 0; j < frames.length; j++) {
          const hj = frames[j]!.rootHints;
          if (!hj) continue;
          if (Math.abs(frames[j]!.time - t) > halfWindowSec) continue;
          if (hj.lowestFootY2d !== undefined && Number.isFinite(hj.lowestFootY2d)) {
            windowFootYs.push(hj.lowestFootY2d);
          }
          if (hj.legLength2d !== undefined && Number.isFinite(hj.legLength2d) && hj.legLength2d > 0.05) {
            windowLegs.push(hj.legLength2d);
          }
        }

        const localLeg = windowLegs.length > 0 ? percentile(windowLegs, 0.5) : globalMedLeg;
        const existing = work[i]!.bonePositions.get('hips') ?? [0, 0, 0];
        let dy = existing[1];
        if (hint.lowestFootY2d !== undefined && windowFootYs.length > 0 && localLeg > 0.05) {
          // 85th percentile of image Y (larger = lower in frame) represents the standing floor line.
          const floorY = percentile(windowFootYs, 0.85);
          const rawLift = (floorY - hint.lowestFootY2d) / localLeg;
          const jumpLift = rawLift > 0.04 ? rawLift - 0.04 : 0;
          dy = clamp(dy + jumpLift, -0.65, 0.9);
        }

        const sign = hint.mirrored ? -1 : 1;
        const dx = clamp(
          sign * ((hint.hipX2d - centerX) * hint.aspectRatio) / Math.max(0.05, localLeg),
          -1.5,
          1.5,
        );
        work[i]!.bonePositions.set('hips', [dx, dy, existing[2]]);
      }
    }
  }

  // Collect all tracked bone IDs, position IDs, and face channel IDs across clip.
  const allBoneIds = new Set<string>();
  const allPosIds = new Set<string>();
  const allFaceIds = new Set<string>();
  for (const w of work) {
    for (const id of w.boneRotations.keys()) allBoneIds.add(id);
    for (const id of w.bonePositions.keys()) allPosIds.add(id);
    for (const ch of w.faceChannels.keys()) allFaceIds.add(ch);
  }

  const n = work.length;
  const nominalDt = 1 / fps;

  // ── Stage 1: 1-2 frame angular outlier rejection (per bone track) ──
  for (const boneId of allBoneIds) {
    // 1-frame spike rejection: q[i] jumps far from both q[i-1] and q[i+1] while neighbors agree.
    for (let i = 1; i < n - 1; i++) {
      const qPrev = work[i - 1]!.boneRotations.get(boneId);
      const qCur = work[i]!.boneRotations.get(boneId);
      const qNext = work[i + 1]!.boneRotations.get(boneId);
      if (!qPrev || !qCur || !qNext) continue;

      const dt1 = Math.max(nominalDt * 0.5, work[i]!.time - work[i - 1]!.time);
      const dt2 = Math.max(nominalDt * 0.5, work[i + 1]!.time - work[i]!.time);
      const thresh1 = Math.max(0.85, maxAngularSpeed * dt1);
      const thresh2 = Math.max(0.85, maxAngularSpeed * dt2);
      const aPrev = qPrev.angleTo(qCur);
      const aNext = qCur.angleTo(qNext);
      const aSpan = qPrev.angleTo(qNext);

      if (aPrev > thresh1 && aNext > thresh2 && aSpan < Math.max(thresh1, thresh2) * 1.1) {
        const spanDt = work[i + 1]!.time - work[i - 1]!.time;
        const alpha = spanDt > 1e-5 ? clamp((work[i]!.time - work[i - 1]!.time) / spanDt, 0, 1) : 0.5;
        work[i]!.boneRotations.set(boneId, slerpShortest(qPrev, qNext, alpha));
      }
    }

    // 2-frame burst outlier rejection: q[i] and q[i+1] jump far from q[i-1] and q[i+2] while bracket agrees.
    for (let i = 1; i < n - 2; i++) {
      const q0 = work[i - 1]!.boneRotations.get(boneId);
      const q1 = work[i]!.boneRotations.get(boneId);
      const q2 = work[i + 1]!.boneRotations.get(boneId);
      const q3 = work[i + 2]!.boneRotations.get(boneId);
      if (!q0 || !q1 || !q2 || !q3) continue;

      const dtIn = Math.max(nominalDt * 0.5, work[i]!.time - work[i - 1]!.time);
      const dtOut = Math.max(nominalDt * 0.5, work[i + 2]!.time - work[i + 1]!.time);
      const threshIn = Math.max(0.95, maxAngularSpeed * dtIn);
      const threshOut = Math.max(0.95, maxAngularSpeed * dtOut);

      if (
        q0.angleTo(q1) > threshIn
        && q2.angleTo(q3) > threshOut
        && q0.angleTo(q3) < Math.max(threshIn, threshOut) * 1.2
      ) {
        const spanDt = work[i + 2]!.time - work[i - 1]!.time;
        const a1 = spanDt > 1e-5 ? clamp((work[i]!.time - work[i - 1]!.time) / spanDt, 0, 1) : 1 / 3;
        const a2 = spanDt > 1e-5 ? clamp((work[i + 1]!.time - work[i - 1]!.time) / spanDt, 0, 1) : 2 / 3;
        work[i]!.boneRotations.set(boneId, slerpShortest(q0, q3, a1));
        work[i + 1]!.boneRotations.set(boneId, slerpShortest(q0, q3, a2));
      }
    }
  }

  // Position 1-frame spike rejection
  for (const posId of allPosIds) {
    for (let i = 1; i < n - 1; i++) {
      const p0 = work[i - 1]!.bonePositions.get(posId);
      const p1 = work[i]!.bonePositions.get(posId);
      const p2 = work[i + 1]!.bonePositions.get(posId);
      if (!p0 || !p1 || !p2) continue;
      const d1 = Math.hypot(p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]);
      const d2 = Math.hypot(p2[0] - p1[0], p2[1] - p1[1], p2[2] - p1[2]);
      const dSpan = Math.hypot(p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]);
      if (d1 > 0.3 && d2 > 0.3 && dSpan < 0.25) {
        const spanDt = work[i + 1]!.time - work[i - 1]!.time;
        const a = spanDt > 1e-5 ? clamp((work[i]!.time - work[i - 1]!.time) / spanDt, 0, 1) : 0.5;
        work[i]!.bonePositions.set(posId, [
          p0[0] + (p2[0] - p0[0]) * a,
          p0[1] + (p2[1] - p0[1]) * a,
          p0[2] + (p2[2] - p0[2]) * a,
        ]);
      }
    }
  }

  // ── Stage 2: Short occlusion gap SLERP / LERP interpolation ──
  if (maxGapSeconds > 0) {
    for (const boneId of allBoneIds) {
      let lastPresent = -1;
      for (let i = 0; i < n; i++) {
        const q = work[i]!.boneRotations.get(boneId);
        if (!q) continue;
        if (lastPresent >= 0 && i - lastPresent > 1) {
          const gapSec = work[i]!.time - work[lastPresent]!.time;
          if (gapSec <= maxGapSeconds && gapSec > 1e-5) {
            const qStart = work[lastPresent]!.boneRotations.get(boneId)!;
            for (let k = lastPresent + 1; k < i; k++) {
              const alpha = clamp((work[k]!.time - work[lastPresent]!.time) / gapSec, 0, 1);
              work[k]!.boneRotations.set(boneId, slerpShortest(qStart, q, alpha));
            }
          }
        }
        lastPresent = i;
      }
    }

    for (const posId of allPosIds) {
      let lastPresent = -1;
      for (let i = 0; i < n; i++) {
        const p = work[i]!.bonePositions.get(posId);
        if (!p) continue;
        if (lastPresent >= 0 && i - lastPresent > 1) {
          const gapSec = work[i]!.time - work[lastPresent]!.time;
          if (gapSec <= maxGapSeconds && gapSec > 1e-5) {
            const pStart = work[lastPresent]!.bonePositions.get(posId)!;
            for (let k = lastPresent + 1; k < i; k++) {
              const a = clamp((work[k]!.time - work[lastPresent]!.time) / gapSec, 0, 1);
              work[k]!.bonePositions.set(posId, [
                pStart[0] + (p[0] - pStart[0]) * a,
                pStart[1] + (p[1] - pStart[1]) * a,
                pStart[2] + (p[2] - pStart[2]) * a,
              ]);
            }
          }
        }
        lastPresent = i;
      }
    }

    for (const ch of allFaceIds) {
      let lastPresent = -1;
      for (let i = 0; i < n; i++) {
        const v = work[i]!.faceChannels.get(ch);
        if (v === undefined) continue;
        if (lastPresent >= 0 && i - lastPresent > 1) {
          const gapSec = work[i]!.time - work[lastPresent]!.time;
          if (gapSec <= maxGapSeconds && gapSec > 1e-5) {
            const vStart = work[lastPresent]!.faceChannels.get(ch)!;
            for (let k = lastPresent + 1; k < i; k++) {
              const a = clamp((work[k]!.time - work[lastPresent]!.time) / gapSec, 0, 1);
              work[k]!.faceChannels.set(ch, vStart + (v - vStart) * a);
            }
          }
        }
        lastPresent = i;
      }
    }
  }

  // ── Stage 3: Zero-phase forward-backward smoothing (contiguous segments only) ──
  if (smoothing > 0.01 && n >= 3) {
    // Map smoothing [0..1] to cutoff frequency [10 Hz .. 1.6 Hz] for forward+backward exponential pass.
    const cutoffHz = 10 - smoothing * 8.4;
    const alphaForDt = (dt: number): number => {
      const r = 2 * Math.PI * cutoffHz * Math.max(1e-4, Math.min(0.25, dt));
      return r / (r + 1);
    };

    // Bone quaternions (forward pass then backward pass on each contiguous segment).
    for (const boneId of allBoneIds) {
      let segStart = -1;
      const smoothSegment = (start: number, end: number) => {
        if (end - start < 2) return;
        // Forward pass
        for (let i = start + 1; i <= end; i++) {
          const prev = work[i - 1]!.boneRotations.get(boneId)!;
          const cur = work[i]!.boneRotations.get(boneId)!;
          const a = alphaForDt(work[i]!.time - work[i - 1]!.time);
          work[i]!.boneRotations.set(boneId, slerpShortest(prev, cur, a));
        }
        // Backward pass (cancels causal phase lag!)
        for (let i = end - 1; i >= start; i--) {
          const next = work[i + 1]!.boneRotations.get(boneId)!;
          const cur = work[i]!.boneRotations.get(boneId)!;
          const a = alphaForDt(work[i + 1]!.time - work[i]!.time);
          work[i]!.boneRotations.set(boneId, slerpShortest(next, cur, a));
        }
      };

      for (let i = 0; i <= n; i++) {
        const has = i < n && work[i]!.boneRotations.has(boneId);
        if (has && segStart < 0) {
          segStart = i;
        } else if (!has && segStart >= 0) {
          smoothSegment(segStart, i - 1);
          segStart = -1;
        }
      }
    }

    // Root positions (forward-backward EMA)
    for (const posId of allPosIds) {
      let segStart = -1;
      const smoothPosSegment = (start: number, end: number) => {
        if (end - start < 2) return;
        for (let i = start + 1; i <= end; i++) {
          const prev = work[i - 1]!.bonePositions.get(posId)!;
          const cur = work[i]!.bonePositions.get(posId)!;
          const a = alphaForDt(work[i]!.time - work[i - 1]!.time);
          work[i]!.bonePositions.set(posId, [
            prev[0] + (cur[0] - prev[0]) * a,
            prev[1] + (cur[1] - prev[1]) * a,
            prev[2] + (cur[2] - prev[2]) * a,
          ]);
        }
        for (let i = end - 1; i >= start; i--) {
          const next = work[i + 1]!.bonePositions.get(posId)!;
          const cur = work[i]!.bonePositions.get(posId)!;
          const a = alphaForDt(work[i + 1]!.time - work[i]!.time);
          work[i]!.bonePositions.set(posId, [
            next[0] + (cur[0] - next[0]) * a,
            next[1] + (cur[1] - next[1]) * a,
            next[2] + (cur[2] - next[2]) * a,
          ]);
        }
      };

      for (let i = 0; i <= n; i++) {
        const has = i < n && work[i]!.bonePositions.has(posId);
        if (has && segStart < 0) segStart = i;
        else if (!has && segStart >= 0) {
          smoothPosSegment(segStart, i - 1);
          segStart = -1;
        }
      }
    }

    // Face channels (forward-backward EMA)
    for (const ch of allFaceIds) {
      let segStart = -1;
      const smoothFaceSegment = (start: number, end: number) => {
        if (end - start < 2) return;
        for (let i = start + 1; i <= end; i++) {
          const prev = work[i - 1]!.faceChannels.get(ch)!;
          const cur = work[i]!.faceChannels.get(ch)!;
          const a = alphaForDt(work[i]!.time - work[i - 1]!.time);
          work[i]!.faceChannels.set(ch, prev + (cur - prev) * a);
        }
        for (let i = end - 1; i >= start; i--) {
          const next = work[i + 1]!.faceChannels.get(ch)!;
          const cur = work[i]!.faceChannels.get(ch)!;
          const a = alphaForDt(work[i + 1]!.time - work[i]!.time);
          work[i]!.faceChannels.set(ch, next + (cur - next) * a);
        }
      };

      for (let i = 0; i <= n; i++) {
        const has = i < n && work[i]!.faceChannels.has(ch);
        if (has && segStart < 0) segStart = i;
        else if (!has && segStart >= 0) {
          smoothFaceSegment(segStart, i - 1);
          segStart = -1;
        }
      }
    }
  }

  // ── Stage 4: Quaternion hemisphere continuity along every bone track ──
  for (const boneId of allBoneIds) {
    let prev: Quaternion | undefined;
    for (let i = 0; i < n; i++) {
      const q = work[i]!.boneRotations.get(boneId);
      if (!q) continue;
      if (prev && prev.dot(q) < 0) {
        q.set(-q.x, -q.y, -q.z, -q.w);
      }
      prev = q;
    }
  }

  return work.map((w) => {
    const boneRotations: Record<string, [number, number, number, number]> = {};
    for (const [id, q] of w.boneRotations.entries()) {
      boneRotations[id] = quatToTuple(q);
    }
    let bonePositions: Record<string, [number, number, number]> | undefined;
    if (w.bonePositions.size > 0) {
      bonePositions = {};
      for (const [id, p] of w.bonePositions.entries()) {
        bonePositions[id] = [p[0], p[1], p[2]];
      }
    }
    let faceChannels: Record<string, number> | undefined;
    if (w.faceChannels.size > 0) {
      faceChannels = {};
      for (const [ch, val] of w.faceChannels.entries()) {
        const clamped = clamp(val, 0, 1);
        if (clamped > 0.005) faceChannels[ch] = clamped;
      }
      if (Object.keys(faceChannels).length === 0) faceChannels = undefined;
    }
    return {
      time: w.time,
      boneRotations,
      ...(bonePositions ? { bonePositions } : {}),
      ...(faceChannels ? { faceChannels } : {}),
      ...(w.coordinateSpace ? { coordinateSpace: w.coordinateSpace } : {}),
    };
  });
}
