import assert from 'node:assert/strict';
import test from 'node:test';
import { AnimationMixer, Bone, Euler, Group, Quaternion, Skeleton, Vector3 } from 'three';
import { AvatarRig } from '../dist/rig/AvatarRig.js';
import { MIXAMO_HUMANOID_RIG_V1 } from '../dist/format/constants.js';
import {
  ChannelMapOneEuroFilter,
  HAND_FINGER_BONE_ALIASES,
  HAND_FINGER_BONE_IDS,
  MOCAP_BODY_BONE_IDS,
  MocapClipRecorder,
  OneEuroFilter,
  QuaternionOneEuroFilter,
  applyMocapFrameToAvatar,
  buildAnimationClipFromFrames,
  calibratePoseBaseline,
  captureMocapBindPose,
  clampedDeltaFromDirs,
  computeHeadCropRect,
  normalizeMediaPipeFaceBlendshapes,
  parseSavedMocapClip,
  postProcessMocapFrames,
  quantizeMocapFrames,
  resolveHandFingerBone,
  resolveMocapBone,
  restoreMocapBindPose,
  sampleMocapFaceChannelsAt,
  sampleMocapFrameAt,
  solveHandLandmarksToRig,
  solvePoseLandmarksToRig,
  solveSingleHandLandmarksToRig,
} from '../dist/mocap/index.js';

function createPose33Landmarks(raisedLeftArm = false) {
  const landmarks = Array.from({ length: 33 }, () => ({ x: 0.5, y: 0.5, z: 0, visibility: 0.95 }));
  landmarks[0] = { x: 0.5, y: 0.2, z: -0.08, visibility: 0.98 }; // nose
  landmarks[7] = { x: 0.45, y: 0.19, z: 0, visibility: 0.95 }; // left ear
  landmarks[8] = { x: 0.55, y: 0.19, z: 0, visibility: 0.95 }; // right ear
  landmarks[11] = { x: 0.42, y: 0.32, z: 0, visibility: 0.98 }; // left shoulder
  landmarks[12] = { x: 0.58, y: 0.32, z: 0, visibility: 0.98 }; // right shoulder
  landmarks[13] = { x: 0.34, y: raisedLeftArm ? 0.18 : 0.44, z: 0, visibility: 0.95 };
  landmarks[14] = { x: 0.66, y: 0.44, z: 0, visibility: 0.95 };
  landmarks[15] = { x: 0.28, y: raisedLeftArm ? 0.08 : 0.55, z: -0.04, visibility: 0.95 };
  landmarks[16] = { x: 0.72, y: 0.55, z: -0.04, visibility: 0.95 };
  landmarks[23] = { x: 0.44, y: 0.58, z: 0, visibility: 0.95 }; // left hip
  landmarks[24] = { x: 0.56, y: 0.58, z: 0, visibility: 0.95 }; // right hip
  landmarks[25] = { x: 0.44, y: 0.76, z: 0, visibility: 0.95 }; // left knee
  landmarks[26] = { x: 0.56, y: 0.76, z: 0, visibility: 0.95 }; // right knee
  landmarks[27] = { x: 0.44, y: 0.93, z: 0, visibility: 0.95 }; // left ankle
  landmarks[28] = { x: 0.56, y: 0.93, z: 0, visibility: 0.95 }; // right ankle
  return landmarks;
}

test('OneEuroFilter reduces high-frequency jitter while remaining finite and responsive', () => {
  const filter = new OneEuroFilter({ minCutoff: 1.2, beta: 0.02 });
  const noisy = [];
  const filtered = [];
  for (let i = 0; i < 40; i++) {
    const val = (i % 2 === 0 ? 0.08 : -0.08);
    noisy.push(val);
    filtered.push(filter.filter(val, i * (1 / 30)));
  }
  const lateFiltered = filtered.slice(10);
  const maxAbs = Math.max(...lateFiltered.map((v) => Math.abs(v)));
  assert.ok(maxAbs < 0.06, `Expected smoothed amplitude < 0.06, got ${maxAbs}`);
});

test('QuaternionOneEuroFilter handles double-cover antipodal sign flips smoothly', () => {
  const qFilter = new QuaternionOneEuroFilter({ minCutoff: 1.5, beta: 0.03 });
  const q1 = new Quaternion().setFromEuler(new Euler(0.2, 0.4, 0));
  const q2 = new Quaternion(-q1.x, -q1.y, -q1.z, -q1.w); // exact same orientation, opposite sign
  const out1 = qFilter.filter(q1, 0);
  const out2 = qFilter.filter(q2, 1 / 30);
  assert.ok(out1.angleTo(out2) < 1e-3);
});

test('ChannelMapOneEuroFilter smooths scalar morph maps independently', () => {
  const bank = new ChannelMapOneEuroFilter({ minCutoff: 1.5, beta: 0.02 });
  const first = bank.filterMap({ jawOpen: 0.8 }, 0);
  const second = bank.filterMap({ jawOpen: 0.2 }, 0.033);
  assert.equal(first.jawOpen, 0.8);
  assert.ok(second.jawOpen < 0.8 && second.jawOpen > 0.2);
});

test('solvePoseLandmarksToRig solves upper-body and limb quaternions cleanly', () => {
  const restPose = createPose33Landmarks(false);
  const baseline = calibratePoseBaseline(restPose, true);
  assert.ok(baseline && baseline.shoulderSpan > 0.05);

  const raisedPose = createPose33Landmarks(true);
  const solved = solvePoseLandmarksToRig(raisedPose, { mirrored: true }, baseline);
  assert.ok(solved.confidence > 0.8);
  assert.ok(solved.boneRotations['spine']);
  assert.ok(solved.boneRotations['arm.upper.left']);
  assert.ok(solved.boneRotations['arm.lower.left']);
  assert.ok(solved.boneRotations['head']);

  for (const tuple of Object.values(solved.boneRotations)) {
    const len = Math.hypot(tuple[0], tuple[1], tuple[2], tuple[3]);
    assert.ok(Math.abs(len - 1) < 1e-3, `Quaternion not unit length: ${len}`);
  }
});

test('normalizeMediaPipeFaceBlendshapes mirrors Left/Right and clamps values', () => {
  const out = normalizeMediaPipeFaceBlendshapes(
    [
      { categoryName: 'eyeBlink_L', score: 0.9 },
      { categoryName: 'jawOpen', score: 0.6 },
      { categoryName: 'unknownChannel', score: 1.0 },
    ],
    { mirrored: true },
  );
  assert.equal(out.eyeBlinkRight, 0.9);
  assert.equal(out.eyeBlinkLeft, undefined);
  assert.equal(out.jawOpen, 0.6);
  assert.equal(out.unknownChannel, undefined);
});

test('MocapClipRecorder records at fixed interval and builds an AnimationClip with bone name mapping', () => {
  const recorder = new MocapClipRecorder({ fps: 30 });
  recorder.start();
  assert.equal(recorder.pushFrame(10.0, { 'arm.upper.left': [0, 0, 0, 1] }), true);
  assert.equal(recorder.pushFrame(10.005, { 'arm.upper.left': [0, 0, 0, 1] }), false); // throttled under 30fps
  const rot = new Quaternion().setFromEuler(new Euler(0, 0, 0.5));
  assert.equal(recorder.pushFrame(10.04, { 'arm.upper.left': [rot.x, rot.y, rot.z, rot.w] }), true);

  const frames = recorder.stop();
  assert.equal(frames.length, 2);

  const clip = recorder.toAnimationClip({
    name: 'WaveTest',
    boneNameMap: { 'arm.upper.left': 'mixamorigLeftArm' },
  });
  assert.equal(clip.name, 'WaveTest');
  assert.equal(clip.tracks.length, 1);
  assert.equal(clip.tracks[0].name, 'mixamorigLeftArm.quaternion');
  assert.equal(clip.tracks[0].times.length, 2);
});

test('quantizeMocapFrames, parseSavedMocapClip, buildAnimationClipFromFrames, and sampleMocapFaceChannelsAt round-trip cleanly', () => {
  const frames = quantizeMocapFrames([
    { time: 0.0, boneRotations: { spine: [0.00012, 0, 0, 1] }, faceChannels: { jawOpen: 0.1, tiny: 0.002 } },
    { time: 0.5, boneRotations: { spine: [0, 0.25, 0, 0.96824] }, faceChannels: { jawOpen: 0.7 } },
  ]);
  assert.equal(frames[0].faceChannels.tiny, undefined);

  const parsed = parseSavedMocapClip({
    version: 1,
    id: 'take-1',
    name: 'Wave Take',
    createdAt: 1000,
    updatedAt: 2000,
    duration: 0.5,
    fps: 30,
    frames,
  });
  assert.ok(parsed);
  assert.equal(parsed.name, 'Wave Take');
  assert.equal(parseSavedMocapClip({ version: 2 }), undefined);

  const built = buildAnimationClipFromFrames(parsed.frames, {
    name: 'mocap:take-1',
    boneNameMap: { spine: 'mixamorigSpine' },
  });
  assert.equal(built.name, 'mocap:take-1');
  assert.equal(built.tracks[0].name, 'mixamorigSpine.quaternion');

  const midFace = sampleMocapFaceChannelsAt(parsed.frames, 0.25, false);
  assert.ok(Math.abs(midFace.jawOpen - 0.4) < 0.01);
});

function createSyntheticHandLandmarks({
  handedness = 'Right',
  curl = 0,
  spread = 0,
  thumbCurl = 0,
} = {}) {
  // Hand held upright, palm facing camera (-z in MediaPipe image space => +z in solver space).
  // MediaPipe HandLandmarker assumes mirrored selfie input:
  //   - MediaPipe 'Right' = subject's anatomical LEFT hand (thumb on smaller image x, -1).
  //   - MediaPipe 'Left'  = subject's anatomical RIGHT hand (thumb on larger image x, +1).
  const thumbDirX = handedness === 'Right' ? -1 : 1;
  const lms = Array.from({ length: 21 }, () => ({ x: 0.5, y: 0.5, z: 0 }));
  const wrist = { x: 0.5, y: 0.8, z: 0 };
  lms[0] = wrist;

  const fingerSpecs = [
    { base: 5, offsetX: thumbDirX * 0.06, fanX: thumbDirX * 0.08 }, // index
    { base: 9, offsetX: thumbDirX * 0.02, fanX: 0 }, // middle
    { base: 13, offsetX: -thumbDirX * 0.02, fanX: -thumbDirX * 0.06 }, // ring
    { base: 17, offsetX: -thumbDirX * 0.06, fanX: -thumbDirX * 0.14 }, // pinky
  ];

  const len = 0.06;
  for (const spec of fingerSpecs) {
    const mcp = { x: wrist.x + spec.offsetX, y: wrist.y - 0.14, z: 0 };
    lms[spec.base] = mcp;
    const lateral = spec.fanX + (spec.base === 5 ? thumbDirX * spread : 0);
    const a1 = curl * 0.9;
    const a2 = a1 + curl * 1.0;
    const a3 = a2 + curl * 0.7;
    const step = (prev, angle, lat) => ({
      x: prev.x + lat * len * Math.cos(angle),
      y: prev.y - len * Math.cos(angle),
      z: prev.z - len * Math.sin(angle),
    });
    const pip = step(mcp, a1, lateral);
    const dip = step(pip, a2, lateral * 0.4);
    const tip = step(dip, a3, 0);
    lms[spec.base + 1] = pip;
    lms[spec.base + 2] = dip;
    lms[spec.base + 3] = tip;
  }

  // Thumb chain (1..4)
  const cmc = { x: wrist.x + thumbDirX * 0.05, y: wrist.y - 0.05, z: 0 };
  const t1Angle = thumbCurl * 0.7;
  const t2Angle = t1Angle + thumbCurl * 0.8;
  const t3Angle = t2Angle + thumbCurl * 0.8;
  const thumbMcp = {
    x: cmc.x + thumbDirX * 0.05 * Math.cos(t1Angle),
    y: cmc.y - 0.05 * Math.cos(t1Angle),
    z: cmc.z - 0.05 * Math.sin(t1Angle),
  };
  const thumbIp = {
    x: thumbMcp.x + thumbDirX * 0.045 * Math.cos(t2Angle),
    y: thumbMcp.y - 0.045 * Math.cos(t2Angle),
    z: thumbMcp.z - 0.045 * Math.sin(t2Angle),
  };
  const thumbTip = {
    x: thumbIp.x + thumbDirX * 0.04 * Math.cos(t3Angle),
    y: thumbIp.y - 0.04 * Math.cos(t3Angle),
    z: thumbIp.z - 0.04 * Math.sin(t3Angle),
  };
  lms[1] = cmc;
  lms[2] = thumbMcp;
  lms[3] = thumbIp;
  lms[4] = thumbTip;

  return lms;
}

test('solveHandLandmarksToRig solves open vs curled fingers with MediaPipe selfie & anatomical handedness', () => {
  assert.equal(HAND_FINGER_BONE_IDS.length, 30);
  assert.ok(HAND_FINGER_BONE_ALIASES['hand.left.index.1'].includes('mixamorigLeftHandIndex1'));

  // MediaPipe 'Right' = subject's anatomical LEFT hand:
  //   - mirrored=true (selfie webcam): anatomical left -> avatar 'right'
  //   - mirrored=false (uploaded video): anatomical left -> avatar 'left'
  const openLms = createSyntheticHandLandmarks({ handedness: 'Right', curl: 0, thumbCurl: 0 });
  const openSolved = solveHandLandmarksToRig(
    [{ landmarks: openLms, handedness: 'Right', score: 0.95 }],
    { mirrored: true },
  );
  assert.deepEqual(openSolved.trackedHands, ['right']);
  assert.ok(openSolved.confidence > 0.9);
  const openIndex1 = openSolved.boneRotations['hand.right.index.1'];
  assert.ok(openIndex1);
  const openEuler = new Euler().setFromQuaternion(new Quaternion(...openIndex1), 'XYZ');
  assert.ok(Math.abs(openEuler.x) < 0.2, `Expected open index curl near 0, got ${openEuler.x}`);

  const fistLms = createSyntheticHandLandmarks({ handedness: 'Right', curl: 1.0, thumbCurl: 0.9 });
  const fistSolvedMirrored = solveHandLandmarksToRig(
    [{ landmarks: fistLms, handedness: 'Right', score: 0.92 }],
    { mirrored: true },
  );
  const fistIndex1 = new Euler().setFromQuaternion(new Quaternion(...fistSolvedMirrored.boneRotations['hand.right.index.1']), 'XYZ');
  const fistIndex2 = new Euler().setFromQuaternion(new Quaternion(...fistSolvedMirrored.boneRotations['hand.right.index.2']), 'XYZ');
  const fistIndex3 = new Euler().setFromQuaternion(new Quaternion(...fistSolvedMirrored.boneRotations['hand.right.index.3']), 'XYZ');
  const fistThumb2 = new Euler().setFromQuaternion(new Quaternion(...fistSolvedMirrored.boneRotations['hand.right.thumb.2']), 'XYZ');
  assert.ok(fistIndex1.x > 0.5 && fistIndex1.x <= 1.48, `Expected positive clamped MCP curl, got ${fistIndex1.x}`);
  assert.ok(fistIndex2.x > 0.6 && fistIndex2.x <= 1.85, `Expected positive clamped PIP curl, got ${fistIndex2.x}`);
  assert.ok(fistIndex3.x > 0.3 && fistIndex3.x <= 1.35, `Expected positive clamped DIP curl, got ${fistIndex3.x}`);
  assert.ok(fistThumb2.x > 0.2 && fistThumb2.x <= 1.15, `Expected positive thumb MCP curl, got ${fistThumb2.x}`);

  // Unmirrored video: MediaPipe 'Right' (anatomical left hand) maps to avatar 'left' with POSITIVE curl (palmar!)
  const unmirroredLeft = solveSingleHandLandmarksToRig(fistLms, 'Right', { mirrored: false });
  assert.equal(unmirroredLeft.side, 'left');
  assert.ok(unmirroredLeft.boneRotations['hand.left.index.1']);
  assert.equal(unmirroredLeft.boneRotations['hand.right.index.1'], undefined);
  const unmirroredLeftIdx1 = new Euler().setFromQuaternion(new Quaternion(...unmirroredLeft.boneRotations['hand.left.index.1']), 'XYZ');
  const unmirroredLeftIdx2 = new Euler().setFromQuaternion(new Quaternion(...unmirroredLeft.boneRotations['hand.left.index.2']), 'XYZ');
  assert.ok(unmirroredLeftIdx1.x > 0.5, `Expected positive unmirrored left MCP curl, got ${unmirroredLeftIdx1.x}`);
  assert.ok(unmirroredLeftIdx2.x > 0.6, `Expected positive unmirrored left PIP curl, got ${unmirroredLeftIdx2.x}`);

  // Explicit anatomicalSide (e.g., from pose wrist crops in video mode) avoids double-inversion!
  const anatomicalLeftSolved = solveHandLandmarksToRig(
    [{ landmarks: fistLms, handedness: 'Left', anatomicalSide: 'left', score: 0.95 }],
    { mirrored: false },
  );
  assert.deepEqual(anatomicalLeftSolved.trackedHands, ['left']);
  const anatLeftIdx1 = new Euler().setFromQuaternion(new Quaternion(...anatomicalLeftSolved.boneRotations['hand.left.index.1']), 'XYZ');
  assert.ok(anatLeftIdx1.x > 0.5, `Expected positive anatomical left MCP curl, got ${anatLeftIdx1.x}`);

  // Extreme curl values remain unit quaternions within anatomical clamps
  const extremeLms = createSyntheticHandLandmarks({ handedness: 'Left', curl: 2.2, spread: 1.5, thumbCurl: 2.0 });
  const extremeSolved = solveHandLandmarksToRig(
    [{ landmarks: extremeLms, handedness: 'Left', score: 0.9 }],
    { mirrored: true },
  );
  assert.deepEqual(extremeSolved.trackedHands, ['left']);
  for (const tuple of Object.values(extremeSolved.boneRotations)) {
    const len = Math.hypot(tuple[0], tuple[1], tuple[2], tuple[3]);
    assert.ok(Math.abs(len - 1) < 1e-3, `Finger quaternion not unit length: ${len}`);
  }
});

test('resolveHandFingerBone resolves Mixamo finger aliases via AvatarRig.resolveBone', () => {
  const bones = [];
  for (const def of MIXAMO_HUMANOID_RIG_V1.bones) {
    if (!def.required) continue;
    const bone = new Bone();
    bone.name = def.aliases[0];
    bones.push(bone);
  }
  const indexBone = new Bone();
  indexBone.name = 'mixamorigLeftHandIndex1';
  const thumbBone = new Bone();
  thumbBone.name = 'mixamorig:RightHandThumb2';
  bones.push(indexBone, thumbBone);

  const root = new Group();
  const rig = new AvatarRig(root, new Skeleton(bones), MIXAMO_HUMANOID_RIG_V1);

  assert.equal(rig.getBone('hand.left.index.1'), undefined);
  assert.equal(resolveHandFingerBone(rig, 'hand.left.index.1'), indexBone);
  assert.equal(resolveHandFingerBone(rig, 'hand.right.thumb.2'), thumbBone);
  assert.equal(resolveHandFingerBone(rig, 'hand.left.pinky.3'), undefined);
});

/**
 * Helper building hip-centered metric 3D MediaPipe Pose `worldLandmarks` in meters:
 * +X right (viewer's right = subject's anatomical left when facing camera), +Y down, +Z away from camera.
 */
function createWorld33Landmarks({
  raiseLeftArm = false,
  bendLeftKnee = false,
  torsoLeanForward = false,
  headTurnLeft = false,
} = {}) {
  const w = Array.from({ length: 33 }, () => ({ x: 0, y: 0, z: 0, visibility: 0.95 }));
  const torsoZ = torsoLeanForward ? -0.18 : 0;
  // Head
  w[0] = { x: headTurnLeft ? 0.055 : 0, y: -0.66, z: torsoZ - 0.1, visibility: 0.98 }; // nose
  w[7] = { x: 0.08, y: -0.68, z: torsoZ, visibility: 0.95 }; // left ear (anatomical left)
  w[8] = { x: -0.08, y: -0.68, z: torsoZ, visibility: 0.95 }; // right ear (anatomical right)
  // Shoulders
  w[11] = { x: 0.18, y: -0.5, z: torsoZ, visibility: 0.98 }; // left shoulder
  w[12] = { x: -0.18, y: -0.5, z: torsoZ, visibility: 0.98 }; // right shoulder
  // Arms (T-pose rest by default; optionally raise anatomical left arm upward)
  w[13] = raiseLeftArm
    ? { x: 0.34, y: -0.72, z: torsoZ, visibility: 0.95 }
    : { x: 0.45, y: -0.5, z: torsoZ, visibility: 0.95 };
  w[15] = raiseLeftArm
    ? { x: 0.48, y: -0.92, z: torsoZ - 0.04, visibility: 0.95 }
    : { x: 0.7, y: -0.5, z: torsoZ, visibility: 0.95 };
  w[14] = { x: -0.45, y: -0.5, z: torsoZ, visibility: 0.95 };
  w[16] = { x: -0.7, y: -0.5, z: torsoZ, visibility: 0.95 };
  // Hips (centered at origin)
  w[23] = { x: 0.1, y: 0, z: 0, visibility: 0.95 }; // left hip
  w[24] = { x: -0.1, y: 0, z: 0, visibility: 0.95 }; // right hip
  // Legs (straight down by default; optionally lift left knee forward & bend shin back)
  w[25] = bendLeftKnee
    ? { x: 0.1, y: 0.32, z: -0.26, visibility: 0.95 }
    : { x: 0.1, y: 0.42, z: 0, visibility: 0.95 };
  w[27] = bendLeftKnee
    ? { x: 0.1, y: 0.68, z: 0.08, visibility: 0.95 }
    : { x: 0.1, y: 0.84, z: 0, visibility: 0.95 };
  w[26] = { x: -0.1, y: 0.42, z: 0, visibility: 0.95 };
  w[28] = { x: -0.1, y: 0.84, z: 0, visibility: 0.95 };
  return w;
}

/**
 * Matching normalized 2D+Z poseLandmarks (facing camera: anatomical left has x > 0.5, right has x < 0.5).
 */
function createCameraSpacePose33({
  raiseLeftArm = false,
  bendLeftKnee = false,
  torsoLeanForward = false,
  headTurnLeft = false,
} = {}) {
  const world = createWorld33Landmarks({ raiseLeftArm, bendLeftKnee, torsoLeanForward, headTurnLeft });
  // Map meters into centered [0..1] square space (1m -> 0.45 normalized units)
  const scale = 0.45;
  return world.map((lm) => ({
    x: 0.5 + lm.x * scale,
    y: 0.55 + lm.y * scale,
    z: lm.z * scale,
    visibility: lm.visibility,
  }));
}

test('solvePoseLandmarksToRig solves metric worldLandmarks with mirrored false/true consistency', () => {
  // Neutral T-pose in worldLandmarks -> near-identity arm/leg/spine rotations
  const tPoseNorm = createCameraSpacePose33();
  const tPoseWorld = createWorld33Landmarks();
  for (const mirrored of [false, true]) {
    const solvedRest = solvePoseLandmarksToRig(tPoseNorm, { mirrored, worldLandmarks: tPoseWorld });
    for (const boneId of ['spine', 'spine2', 'arm.upper.left', 'arm.upper.right', 'leg.upper.left', 'leg.upper.right']) {
      const q = new Quaternion(...solvedRest.boneRotations[boneId]);
      assert.ok(q.angleTo(new Quaternion()) < 0.05, `Expected near-identity ${boneId} (mirrored=${mirrored}), angle=${q.angleTo(new Quaternion())}`);
    }
  }

  // Raised anatomical left arm + bent left knee + torso forward lean + head turn left
  const actionOpts = {
    raiseLeftArm: true,
    bendLeftKnee: true,
    torsoLeanForward: true,
    headTurnLeft: true,
  };
  const actionNorm = createCameraSpacePose33(actionOpts);
  const actionWorld = createWorld33Landmarks(actionOpts);

  // Unmirrored (video mode): anatomical left arm -> avatar left arm (+X rotated upward to +Y)
  const solvedUnmirroredWorld = solvePoseLandmarksToRig(actionNorm, { mirrored: false, worldLandmarks: actionWorld });
  const solvedUnmirroredNorm = solvePoseLandmarksToRig(actionNorm, { mirrored: false });

  const leftArmDirWorld = new Vector3(1, 0, 0).applyQuaternion(new Quaternion(...solvedUnmirroredWorld.boneRotations['arm.upper.left']));
  const leftArmDirNorm = new Vector3(1, 0, 0).applyQuaternion(new Quaternion(...solvedUnmirroredNorm.boneRotations['arm.upper.left']));
  assert.ok(leftArmDirWorld.y > 0.5, `Expected raised left arm +Y (world), got ${leftArmDirWorld.y}`);
  assert.ok(leftArmDirNorm.y > 0.5, `Expected raised left arm +Y (norm), got ${leftArmDirNorm.y}`);
  assert.ok(leftArmDirWorld.distanceTo(leftArmDirNorm) < 0.05, 'World and normalized arm directions should align');

  const rightArmDirWorld = new Vector3(-1, 0, 0).applyQuaternion(new Quaternion(...solvedUnmirroredWorld.boneRotations['arm.upper.right']));
  assert.ok(Math.abs(rightArmDirWorld.y) < 0.05, 'Unraised right arm should remain horizontal');

  // Knee lift forward (+Z) and shin bend backward (-Z)
  const thighDirWorld = new Vector3(0, -1, 0).applyQuaternion(new Quaternion(...solvedUnmirroredWorld.boneRotations['leg.upper.left']));
  const thighDirNorm = new Vector3(0, -1, 0).applyQuaternion(new Quaternion(...solvedUnmirroredNorm.boneRotations['leg.upper.left']));
  assert.ok(thighDirWorld.z > 0.4, `Expected lifted left thigh +Z, got ${thighDirWorld.z}`);
  assert.ok(thighDirWorld.distanceTo(thighDirNorm) < 0.05, 'World and normalized thigh directions should align');

  const shinLocalWorld = new Vector3(0, -1, 0).applyQuaternion(new Quaternion(...solvedUnmirroredWorld.boneRotations['leg.lower.left']));
  assert.ok(shinLocalWorld.z < -0.4, `Expected bent knee shin -Z in parent space, got ${shinLocalWorld.z}`);

  // Torso forward lean -> positive X pitch on spine, matching normalized sign
  const spineWorldEuler = new Euler().setFromQuaternion(new Quaternion(...solvedUnmirroredWorld.boneRotations['spine']), 'YXZ');
  const spineNormEuler = new Euler().setFromQuaternion(new Quaternion(...solvedUnmirroredNorm.boneRotations['spine']), 'YXZ');
  assert.ok(spineWorldEuler.x > 0.08 && spineNormEuler.x > 0.08, `Expected positive forward spine pitch, got world=${spineWorldEuler.x}, norm=${spineNormEuler.x}`);

  // Head turn left -> positive Y yaw when unmirrored, negative Y yaw when mirrored
  const headUnmirrored = new Euler().setFromQuaternion(new Quaternion(...solvedUnmirroredWorld.boneRotations['head']), 'YXZ');
  const solvedMirroredWorld = solvePoseLandmarksToRig(actionNorm, { mirrored: true, worldLandmarks: actionWorld });
  const headMirrored = new Euler().setFromQuaternion(new Quaternion(...solvedMirroredWorld.boneRotations['head']), 'YXZ');
  assert.ok(headUnmirrored.y > 0.2, `Expected positive head yaw when unmirrored, got ${headUnmirrored.y}`);
  assert.ok(headMirrored.y < -0.2, `Expected negative head yaw when mirrored, got ${headMirrored.y}`);

  // Mirrored swaps anatomical left raised arm onto avatar right arm
  const mirroredRightArm = new Vector3(-1, 0, 0).applyQuaternion(new Quaternion(...solvedMirroredWorld.boneRotations['arm.upper.right']));
  const mirroredLeftArm = new Vector3(1, 0, 0).applyQuaternion(new Quaternion(...solvedMirroredWorld.boneRotations['arm.upper.left']));
  assert.ok(mirroredRightArm.y > 0.5, `Expected mirrored raised arm on avatar right, got ${mirroredRightArm.y}`);
  assert.ok(Math.abs(mirroredLeftArm.y) < 0.05, `Expected avatar left arm to stay horizontal when mirrored, got ${mirroredLeftArm.y}`);
});

test('solvePoseLandmarksToRig worldLandmarks visibility gating and short-array fallback', () => {
  const norm = createCameraSpacePose33({ raiseLeftArm: true });
  const world = createWorld33Landmarks({ raiseLeftArm: true });

  // Visibility from poseLandmarks gates worldLandmarks bones
  const occludedNorm = norm.map((lm, i) => (i === 13 || i === 15 ? { ...lm, visibility: 0.1 } : lm));
  const occludedSolved = solvePoseLandmarksToRig(occludedNorm, { mirrored: false, worldLandmarks: world });
  assert.equal(occludedSolved.boneRotations['arm.upper.left'], undefined);
  assert.equal(occludedSolved.boneRotations['arm.lower.left'], undefined);
  assert.ok(occludedSolved.boneRotations['arm.upper.right']);

  // Falls back to worldLandmarks[i].visibility ?? 1 when poseLandmarks omits visibility
  const noVisNorm = norm.map(({ x, y, z }) => ({ x, y, z }));
  const worldWithLowRightArm = world.map((lm, i) => (i === 14 ? { ...lm, visibility: 0.1 } : { x: lm.x, y: lm.y, z: lm.z }));
  const fallbackVisSolved = solvePoseLandmarksToRig(noVisNorm, { mirrored: false, worldLandmarks: worldWithLowRightArm });
  assert.ok(fallbackVisSolved.boneRotations['arm.upper.left']);
  assert.equal(fallbackVisSolved.boneRotations['arm.upper.right'], undefined);

  // Short/missing worldLandmarks falls back identically to normalized poseLandmarks
  const baselineNorm = solvePoseLandmarksToRig(norm, { mirrored: false });
  const shortWorld = solvePoseLandmarksToRig(norm, { mirrored: false, worldLandmarks: world.slice(0, 10) });
  assert.deepEqual(shortWorld, baselineNorm);
});

test('computeHeadCropRect handles wide shots, edge clamping, close-ups, and missing landmarks', () => {
  // Wide full-body 1280x720 shot: person occupies ~75% height, head ~11% height
  const wideLms = Array.from({ length: 33 }, () => ({ x: 0.5, y: 0.5, z: 0, visibility: 0.95 }));
  wideLms[0] = { x: 0.5, y: 0.18, z: -0.05, visibility: 0.98 }; // nose
  wideLms[7] = { x: 0.52, y: 0.175, z: 0, visibility: 0.95 }; // left ear
  wideLms[8] = { x: 0.48, y: 0.175, z: 0, visibility: 0.95 }; // right ear
  wideLms[11] = { x: 0.55, y: 0.27, z: 0, visibility: 0.98 }; // left shoulder
  wideLms[12] = { x: 0.45, y: 0.27, z: 0, visibility: 0.98 }; // right shoulder

  const rect = computeHeadCropRect(wideLms, 1280, 720);
  assert.ok(rect, 'Expected valid head crop rect for wide full-body shot');
  assert.equal(rect.sw, rect.sh, 'Crop rect must be square');
  assert.ok(rect.sx >= 0 && rect.sy >= 0, 'Origin must be >= 0');
  assert.ok(rect.sx + rect.sw <= 1280 && rect.sy + rect.sh <= 720, 'Rect must be clamped within frame');
  assert.ok(rect.sh / 720 < 0.42, `Expected sh/frameHeight < 0.42, got ${rect.sh / 720}`);
  // Nose pixel (640, 129.6) should lie inside the returned crop box
  assert.ok(rect.sx <= 640 && 640 <= rect.sx + rect.sw);
  assert.ok(rect.sy <= 130 && 130 <= rect.sy + rect.sh);

  // Corner clamping: head near top-left edge stays square and strictly inside bounds
  const cornerLms = wideLms.map((lm) => ({ ...lm, x: lm.x - 0.48, y: lm.y - 0.16 }));
  const cornerRect = computeHeadCropRect(cornerLms, 1280, 720);
  assert.ok(cornerRect);
  assert.equal(cornerRect.sw, cornerRect.sh);
  assert.equal(cornerRect.sx, 0);
  assert.equal(cornerRect.sy, 0);
  assert.ok(cornerRect.sx + cornerRect.sw <= 1280 && cornerRect.sy + cornerRect.sh <= 720);

  // Bottom-right corner clamping
  const brLms = wideLms.map((lm) => ({ ...lm, x: lm.x + 0.48, y: lm.y + 0.78 }));
  const brRect = computeHeadCropRect(brLms, 1280, 720);
  assert.ok(brRect);
  assert.equal(brRect.sw, brRect.sh);
  assert.ok(brRect.sx >= 0 && brRect.sy >= 0);
  assert.equal(brRect.sx + brRect.sw, 1280);
  assert.equal(brRect.sy + brRect.sh, 720);

  // Partial anchors (ears hidden, nose + shoulders visible) still produces a valid square crop
  const shouldersOnlyLms = wideLms.map((lm, i) => (i === 7 || i === 8 ? { ...lm, visibility: 0.05 } : lm));
  const shouldersOnlyRect = computeHeadCropRect(shouldersOnlyLms, 1280, 720);
  assert.ok(shouldersOnlyRect);
  assert.equal(shouldersOnlyRect.sw, shouldersOnlyRect.sh);

  // Close-up shot: face already large relative to frame height -> returns undefined
  const closeupLms = Array.from({ length: 33 }, () => ({ x: 0.5, y: 0.5, z: 0, visibility: 0.95 }));
  closeupLms[0] = { x: 0.5, y: 0.42, z: -0.1, visibility: 0.98 };
  closeupLms[7] = { x: 0.6, y: 0.41, z: 0, visibility: 0.95 };
  closeupLms[8] = { x: 0.4, y: 0.41, z: 0, visibility: 0.95 };
  closeupLms[11] = { x: 0.72, y: 0.78, z: 0, visibility: 0.98 };
  closeupLms[12] = { x: 0.28, y: 0.78, z: 0, visibility: 0.98 };
  assert.equal(computeHeadCropRect(closeupLms, 1280, 720), undefined);

  // Missing landmarks, low visibility, and invalid frame dimensions -> undefined
  assert.equal(computeHeadCropRect([], 1280, 720), undefined);
  const lowVisNose = wideLms.map((lm, i) => (i === 0 ? { ...lm, visibility: 0.1 } : lm));
  assert.equal(computeHeadCropRect(lowVisNose, 1280, 720), undefined);
  const noseOnly = wideLms.map((lm, i) => (i === 0 ? lm : { ...lm, visibility: 0.05 }));
  assert.equal(computeHeadCropRect(noseOnly, 1280, 720), undefined);
  assert.equal(computeHeadCropRect(wideLms, 0, 720), undefined);
  assert.equal(computeHeadCropRect(wideLms, 1280, -10), undefined);
});

/**
 * Builds a realistic Avatar Studio humanoid rig matching `studio-female-body-v1.glb` /
 * `studio-male-body-v1.glb`:
 * - Lowercase `humanoidRig` semantic IDs (`root`, `leftarm`, `leftforearm`, `leftupleg`, ...)
 * - `mixamorigHips` rotated -90° around Y (`localQ = [0, -0.7071, 0, 0.7071]`) so torso/head
 *   have local +X = world +Z and local +Z = world -X
 * - Deep ~60° A-pose arms with local +Y along bone and local +X = world +Z
 * - Flipped leg bones (`wX ≈ +Z`, `wY ≈ -Y`, `wZ ≈ +X`)
 * - Unmirrored finger local axes (`wX ≈ +Z` on BOTH left and right hands)
 */
function createStudioAPoseRig() {
  const mkBone = (name, pos, quat) => {
    const b = new Bone();
    b.name = name;
    b.position.set(pos[0], pos[1], pos[2]);
    b.quaternion.set(quat[0], quat[1], quat[2], quat[3]).normalize();
    return b;
  };

  const hips = mkBone('mixamorigHips', [0, 0.58, 0], [0, -Math.SQRT1_2, 0, Math.SQRT1_2]);
  const spine = mkBone('mixamorigSpine', [0, 0.035, 0], [0, 0, 0, 1]);
  const spine1 = mkBone('mixamorigSpine1', [0, 0.06, 0], [-0.001, 0.036, 0.036, 0.999]);
  const spine2 = mkBone('mixamorigSpine2', [0, 0.06, 0], [-0.026, 0.127, 0.126, 0.984]);
  const neck = mkBone('mixamorigNeck', [0, 0.07, 0], [0.018, -0.246, -0.254, 0.935]);
  const head = mkBone('mixamorigHead', [0, 0.065, 0], [0, 0, 0, 1]);
  const headTop = mkBone('mixamorigHeadTop_End', [0, 0.15, 0], [0, 0, 0, 1]);

  // Left arm chain (~60° A-pose matching studio-female-body-v1.glb)
  const leftShoulder = mkBone('mixamorigLeftShoulder', [0, 0.05, -0.014], [-0.765, 0.033, -0.226, 0.602]);
  const leftArm = mkBone('mixamorigLeftArm', [0, 0.04, 0], [-0.364, 0, 0, 0.932]);
  const leftForeArm = mkBone('mixamorigLeftForeArm', [0, 0.12, 0], [0.046, 0.076, -0.133, 0.987]);
  const leftHand = mkBone('mixamorigLeftHand', [0, 0.11, 0], [-0.053, -0.019, 0.019, 0.998]);
  // Left hand fingers with unmirrored wX ≈ +Z (positive local +X rotates dorsally on Studio rig!)
  const leftIndex1 = mkBone('mixamorigLeftHandIndex1', [0.02, 0.055, 0], [0, 0, 0, 1]);
  const leftIndex2 = mkBone('mixamorigLeftHandIndex2', [0, 0.03, 0], [0, 0, 0, 1]);
  const leftMiddle1 = mkBone('mixamorigLeftHandMiddle1', [0, 0.06, 0], [0, 0, 0, 1]);
  const leftMiddle2 = mkBone('mixamorigLeftHandMiddle2', [0, 0.03, 0], [0, 0, 0, 1]);
  const leftPinky1 = mkBone('mixamorigLeftHandPinky1', [-0.02, 0.05, 0], [0, 0, 0, 1]);
  const leftPinky2 = mkBone('mixamorigLeftHandPinky2', [0, 0.025, 0], [0, 0, 0, 1]);

  // Right arm chain (~60° A-pose)
  const rightShoulder = mkBone('mixamorigRightShoulder', [0, 0.05, 0.014], [0.797, -0.226, 0.033, 0.559]);
  const rightArm = mkBone('mixamorigRightArm', [0, 0.04, 0], [0.364, 0, 0, 0.932]);
  const rightForeArm = mkBone('mixamorigRightForeArm', [0, 0.12, 0], [-0.02, 0.244, -0.139, 0.959]);
  const rightHand = mkBone('mixamorigRightHand', [0, 0.11, 0], [0.046, -0.046, 0.034, 0.997]);
  const rightIndex1 = mkBone('mixamorigRightHandIndex1', [0.02, 0.055, 0], [0, 0, 0, 1]);
  const rightIndex2 = mkBone('mixamorigRightHandIndex2', [0, 0.03, 0], [0, 0, 0, 1]);
  const rightMiddle1 = mkBone('mixamorigRightHandMiddle1', [0, 0.06, 0], [0, 0, 0, 1]);
  const rightMiddle2 = mkBone('mixamorigRightHandMiddle2', [0, 0.03, 0], [0, 0, 0, 1]);
  const rightPinky1 = mkBone('mixamorigRightHandPinky1', [-0.02, 0.05, 0], [0, 0, 0, 1]);
  const rightPinky2 = mkBone('mixamorigRightHandPinky2', [0, 0.025, 0], [0, 0, 0, 1]);

  // Left & Right leg chains (flipped local frame under -90° Y hips)
  const leftUpLeg = mkBone('mixamorigLeftUpLeg', [0, -0.02, -0.045], [-1, 0.008, 0.008, 0.017]);
  const leftLeg = mkBone('mixamorigLeftLeg', [0, 0.23, 0], [0.043, -0.045, 0.046, 0.997]);
  const leftFoot = mkBone('mixamorigLeftFoot', [0, 0.27, 0], [0.227, 0.394, -0.471, 0.756]);
  const leftToe = mkBone('mixamorigLeftToeBase', [0, 0.09, 0], [0, 0, 0, 1]);

  const rightUpLeg = mkBone('mixamorigRightUpLeg', [0, -0.02, 0.045], [1, -0.009, -0.009, 0.017]);
  const rightLeg = mkBone('mixamorigRightLeg', [0, 0.23, 0], [-0.037, -0.053, 0.051, 0.997]);
  const rightFoot = mkBone('mixamorigRightFoot', [0, 0.27, 0], [0.235, 0.492, -0.469, 0.695]);
  const rightToe = mkBone('mixamorigRightToeBase', [0, 0.09, 0], [0, 0, 0, 1]);

  hips.add(spine, leftUpLeg, rightUpLeg);
  spine.add(spine1);
  spine1.add(spine2);
  spine2.add(neck, leftShoulder, rightShoulder);
  neck.add(head);
  head.add(headTop);

  leftShoulder.add(leftArm);
  leftArm.add(leftForeArm);
  leftForeArm.add(leftHand);
  leftHand.add(leftIndex1, leftMiddle1, leftPinky1);
  leftIndex1.add(leftIndex2);
  leftMiddle1.add(leftMiddle2);
  leftPinky1.add(leftPinky2);

  rightShoulder.add(rightArm);
  rightArm.add(rightForeArm);
  rightForeArm.add(rightHand);
  rightHand.add(rightIndex1, rightMiddle1, rightPinky1);
  rightIndex1.add(rightIndex2);
  rightMiddle1.add(rightMiddle2);
  rightPinky1.add(rightPinky2);

  leftUpLeg.add(leftLeg);
  leftLeg.add(leftFoot);
  leftFoot.add(leftToe);

  rightUpLeg.add(rightLeg);
  rightLeg.add(rightFoot);
  rightFoot.add(rightToe);

  const root = new Group();
  root.add(hips);
  root.updateMatrixWorld(true);

  const allBones = [
    hips, spine, spine1, spine2, neck, head, headTop,
    leftShoulder, leftArm, leftForeArm, leftHand,
    leftIndex1, leftIndex2, leftMiddle1, leftMiddle2, leftPinky1, leftPinky2,
    rightShoulder, rightArm, rightForeArm, rightHand,
    rightIndex1, rightIndex2, rightMiddle1, rightMiddle2, rightPinky1, rightPinky2,
    leftUpLeg, leftLeg, leftFoot, leftToe,
    rightUpLeg, rightLeg, rightFoot, rightToe,
  ];
  const skeleton = new Skeleton(allBones);
  skeleton.calculateInverses();

  const studioRigDef = {
    id: 'interverse:rig/stylized-humanoid',
    version: '1.0.0',
    upAxis: '+Y',
    forwardAxis: '+Z',
    handedness: 'right',
    unitsPerMeter: 1,
    referencePose: 'A',
    rootMotionBone: 'root',
    bones: [
      { id: 'root', aliases: ['mixamorigHips'], required: true },
      ...[
        'Spine', 'Spine1', 'Spine2', 'Neck', 'Head',
        'LeftShoulder', 'LeftArm', 'LeftForeArm', 'LeftHand',
        'RightShoulder', 'RightArm', 'RightForeArm', 'RightHand',
        'LeftUpLeg', 'LeftLeg', 'LeftFoot', 'LeftToeBase',
        'RightUpLeg', 'RightLeg', 'RightFoot', 'RightToeBase',
      ].map((b) => ({ id: b.toLowerCase(), aliases: [`mixamorig${b}`], required: true })),
    ],
  };

  const rig = new AvatarRig(root, skeleton, studioRigDef);
  return { root, skeleton, rig };
}

function worldBoneDir(a, b) {
  const pa = new Vector3();
  const pb = new Vector3();
  a.getWorldPosition(pa);
  b.getWorldPosition(pb);
  return pb.sub(pa).normalize();
}

test('clampedDeltaFromDirs clamps angles > maxAngleRad cleanly without Three.js self-aliasing snap to identity', () => {
  const rest = new Vector3(1, 0, 0);
  const maxRad = Math.PI * 0.78; // 140.4 deg
  for (const deg of [141, 160, 175]) {
    const rad = (deg * Math.PI) / 180;
    const target = new Vector3(Math.cos(rad), Math.sin(rad), 0);
    const q = clampedDeltaFromDirs(rest, target, maxRad);
    const outAngle = q.angleTo(new Quaternion());
    assert.ok(
      Math.abs(outAngle - maxRad) < 0.02,
      `Expected angle clamped near ${(maxRad * 180 / Math.PI).toFixed(1)}° for target=${deg}°, got ${(outAngle * 180 / Math.PI).toFixed(1)}°`,
    );
  }
});

test('resolveMocapBone and captureMocapBindPose bind Studio lowercase A-pose rig and ignore pre-existing animated poses', () => {
  const { root, rig } = createStudioAPoseRig();

  // Every canonical body bone ID resolves on Studio lowercase humanoidRig (previously 8 limb bones dropped!)
  for (const id of MOCAP_BODY_BONE_IDS) {
    assert.ok(resolveMocapBone(rig, id, root), `Expected resolveMocapBone to find "${id}" on Studio rig`);
  }

  // Scramble the avatar into a heavily animated pose before capturing bind pose
  const leftArm = resolveMocapBone(rig, 'arm.upper.left', root);
  const hips = resolveMocapBone(rig, 'hips', root);
  const trueLeftArmBindQ = leftArm.quaternion.clone();
  const animatedQ = new Quaternion().setFromEuler(new Euler(1.1, -0.8, 0.6));
  leftArm.quaternion.copy(animatedQ);
  hips.position.set(0.5, 0.9, -0.3);
  root.updateMatrixWorld(true);

  const bindPose = captureMocapBindPose(rig, root);

  // Capture restored true bind pose (via skeleton.pose()) AND left current animated pose untouched (no pop!)
  assert.ok(
    bindPose.bones.get('arm.upper.left').restLocalQuat.angleTo(trueLeftArmBindQ) < 1e-4,
    'captureMocapBindPose must capture true bind pose via skeleton.pose(), not animated quaternion',
  );
  assert.ok(
    leftArm.quaternion.angleTo(animatedQ) < 1e-4,
    'captureMocapBindPose must restore pre-capture animated pose without visual pop',
  );
  assert.ok(bindPose.hipsLegHeight > 0.45 && bindPose.hipsLegHeight < 0.65);

  // Restore helper resets back to true bind pose cleanly
  restoreMocapBindPose(bindPose);
  assert.ok(leftArm.quaternion.angleTo(trueLeftArmBindQ) < 1e-4);
  assert.ok(hips.position.distanceTo(new Vector3(0, 0.58, 0)) < 1e-4);
});

test('top-down world-canonical retargeting achieves <5° directional accuracy on Studio -90° Y A-pose rig across full 3D poses', () => {
  const { root, rig } = createStudioAPoseRig();
  const bindPose = captureMocapBindPose(rig, root);
  const bone = (id) => bindPose.bones.get(id).bone;

  const makeBase = () => {
    const w = Array.from({ length: 33 }, () => ({ x: 0, y: 0, z: 0, visibility: 0.99, presence: 0.99 }));
    w[0] = { x: 0, y: -0.68, z: -0.1, visibility: 0.99, presence: 0.99 };
    w[7] = { x: 0.08, y: -0.68, z: 0, visibility: 0.99, presence: 0.99 };
    w[8] = { x: -0.08, y: -0.68, z: 0, visibility: 0.99, presence: 0.99 };
    w[11] = { x: 0.18, y: -0.5, z: 0, visibility: 0.99, presence: 0.99 };
    w[12] = { x: -0.18, y: -0.5, z: 0, visibility: 0.99, presence: 0.99 };
    w[13] = { x: 0.21, y: -0.22, z: 0, visibility: 0.99, presence: 0.99 };
    w[15] = { x: 0.22, y: 0.05, z: -0.02, visibility: 0.99, presence: 0.99 };
    w[14] = { x: -0.21, y: -0.22, z: 0, visibility: 0.99, presence: 0.99 };
    w[16] = { x: -0.22, y: 0.05, z: -0.02, visibility: 0.99, presence: 0.99 };
    w[23] = { x: 0.1, y: 0, z: 0, visibility: 0.99, presence: 0.99 };
    w[24] = { x: -0.1, y: 0, z: 0, visibility: 0.99, presence: 0.99 };
    w[25] = { x: 0.1, y: 0.42, z: 0, visibility: 0.99, presence: 0.99 };
    w[26] = { x: -0.1, y: 0.42, z: 0, visibility: 0.99, presence: 0.99 };
    w[27] = { x: 0.1, y: 0.84, z: 0, visibility: 0.99, presence: 0.99 };
    w[28] = { x: -0.1, y: 0.84, z: 0, visibility: 0.99, presence: 0.99 };
    return w;
  };

  const degErr = (a, b) => (a.angleTo(b) * 180) / Math.PI;
  const pt = (w, i) => new Vector3(w[i].x, -w[i].y, -w[i].z);

  // 1. Neutral standing with arms hanging down (previously 84°–99° forward/backward explosion!)
  {
    const w = makeBase();
    const solved = solvePoseLandmarksToRig(w, { mirrored: false, worldLandmarks: w });
    applyMocapFrameToAvatar(bindPose, solved);
    root.updateMatrixWorld(true);
    assert.ok(degErr(pt(w, 13).sub(pt(w, 11)).normalize(), worldBoneDir(bone('arm.upper.left'), bone('arm.lower.left'))) < 2);
    assert.ok(degErr(pt(w, 14).sub(pt(w, 12)).normalize(), worldBoneDir(bone('arm.upper.right'), bone('arm.lower.right'))) < 2);
    assert.ok(degErr(pt(w, 25).sub(pt(w, 23)).normalize(), worldBoneDir(bone('leg.upper.left'), bone('leg.lower.left'))) < 2);
    assert.ok(Math.abs(bone('hips').position.y - bindPose.bones.get('hips').restLocalPos.y) < 1e-4);
  }

  // 2. T-pose (previously stuck in 60° A-pose!)
  {
    const w = makeBase();
    w[13] = { x: 0.45, y: -0.5, z: 0, visibility: 0.99, presence: 0.99 };
    w[15] = { x: 0.7, y: -0.5, z: 0, visibility: 0.99, presence: 0.99 };
    w[14] = { x: -0.45, y: -0.5, z: 0, visibility: 0.99, presence: 0.99 };
    w[16] = { x: -0.7, y: -0.5, z: 0, visibility: 0.99, presence: 0.99 };
    const solved = solvePoseLandmarksToRig(w, { mirrored: false, worldLandmarks: w });
    applyMocapFrameToAvatar(bindPose, solved);
    root.updateMatrixWorld(true);
    assert.ok(degErr(new Vector3(1, 0, 0), worldBoneDir(bone('arm.upper.left'), bone('arm.lower.left'))) < 1);
    assert.ok(degErr(new Vector3(-1, 0, 0), worldBoneDir(bone('arm.upper.right'), bone('arm.lower.right'))) < 1);
  }

  // 3. Crossed arms over chest (>155° from T-pose — previously snapped to identity!)
  {
    const w = makeBase();
    w[13] = { x: -0.08, y: -0.46, z: -0.1, visibility: 0.99, presence: 0.99 };
    w[15] = { x: -0.18, y: -0.52, z: -0.22, visibility: 0.99, presence: 0.99 };
    const solved = solvePoseLandmarksToRig(w, { mirrored: false, worldLandmarks: w });
    applyMocapFrameToAvatar(bindPose, solved);
    root.updateMatrixWorld(true);
    assert.ok(degErr(pt(w, 13).sub(pt(w, 11)).normalize(), worldBoneDir(bone('arm.upper.left'), bone('arm.lower.left'))) < 2);
    assert.ok(degErr(pt(w, 15).sub(pt(w, 13)).normalize(), worldBoneDir(bone('arm.lower.left'), bone('hand.left'))) < 2);
  }

  // 4. Deep squat (>125° knee bend) drops hips vertically and hits exact leg directions
  {
    const w = makeBase();
    w[25] = { x: 0.14, y: 0.08, z: -0.4, visibility: 0.99, presence: 0.99 };
    w[27] = { x: 0.12, y: 0.44, z: -0.16, visibility: 0.99, presence: 0.99 };
    w[26] = { x: -0.14, y: 0.08, z: -0.4, visibility: 0.99, presence: 0.99 };
    w[28] = { x: -0.12, y: 0.44, z: -0.16, visibility: 0.99, presence: 0.99 };
    const solved = solvePoseLandmarksToRig(w, { mirrored: false, worldLandmarks: w });
    applyMocapFrameToAvatar(bindPose, solved);
    root.updateMatrixWorld(true);
    assert.ok(degErr(pt(w, 25).sub(pt(w, 23)).normalize(), worldBoneDir(bone('leg.upper.left'), bone('leg.lower.left'))) < 2);
    assert.ok(degErr(pt(w, 27).sub(pt(w, 25)).normalize(), worldBoneDir(bone('leg.lower.left'), bone('foot.left'))) < 2);
    const dy = bone('hips').position.y - bindPose.bones.get('hips').restLocalPos.y;
    assert.ok(dy < -0.15, `Expected deep squat hips drop < -0.15m, got ${dy}`);
  }

  // 5. 45° torso twist + arms pointing forward (+Z) — no ±37° clamp & full parent twist compensation!
  {
    const w = makeBase();
    const c = Math.cos(Math.PI / 4);
    const s = Math.sin(Math.PI / 4);
    w[11] = { x: 0.18 * c, y: -0.5, z: 0.18 * s, visibility: 0.99, presence: 0.99 };
    w[12] = { x: -0.18 * c, y: -0.5, z: -0.18 * s, visibility: 0.99, presence: 0.99 };
    w[13] = { x: w[11].x, y: -0.5, z: w[11].z - 0.28, visibility: 0.99, presence: 0.99 };
    w[15] = { x: w[11].x, y: -0.5, z: w[11].z - 0.54, visibility: 0.99, presence: 0.99 };
    const solved = solvePoseLandmarksToRig(w, { mirrored: false, worldLandmarks: w });
    applyMocapFrameToAvatar(bindPose, solved);
    root.updateMatrixWorld(true);
    const chestEuler = new Euler().setFromQuaternion(new Quaternion(...solved.boneRotations['spine2']), 'YXZ');
    assert.ok(Math.abs((chestEuler.y * 180) / Math.PI - 45) < 2, `Expected 45° chest yaw, got ${(chestEuler.y * 180) / Math.PI}°`);
    assert.ok(degErr(new Vector3(0, 0, 1), worldBoneDir(bone('arm.upper.left'), bone('arm.lower.left'))) < 2);
  }

  // 6. 30° forward torso lean pitches forward (+Z), NOT sideways (±X)!
  {
    const w = makeBase();
    w[11] = { x: 0.18, y: -0.433, z: -0.25, visibility: 0.99, presence: 0.99 };
    w[12] = { x: -0.18, y: -0.433, z: -0.25, visibility: 0.99, presence: 0.99 };
    const solved = solvePoseLandmarksToRig(w, { mirrored: false, worldLandmarks: w });
    applyMocapFrameToAvatar(bindPose, solved);
    root.updateMatrixWorld(true);
    const sp2 = bindPose.bones.get('spine2');
    const localUp = new Vector3(0, 1, 0).applyQuaternion(sp2.restWorldQuat.clone().invert());
    const wq = new Quaternion();
    sp2.bone.getWorldQuaternion(wq);
    const chestUp = localUp.applyQuaternion(wq);
    assert.ok(degErr(new Vector3(0, 0.866, 0.5), chestUp) < 2, `Expected forward torso lean, got ${chestUp.toArray()}`);
  }

  // 7. Head nod down pitches forward/down at exact 1.0x (NOT 1.35x, NOT sideways roll!)
  {
    const w = makeBase();
    w[0] = { x: 0, y: -0.64, z: -0.09, visibility: 0.99, presence: 0.99 };
    const solved = solvePoseLandmarksToRig(w, { mirrored: false, worldLandmarks: w });
    applyMocapFrameToAvatar(bindPose, solved);
    root.updateMatrixWorld(true);
    const headData = bindPose.bones.get('head');
    const localFwd = new Vector3(0, 0, 1).applyQuaternion(headData.restWorldQuat.clone().invert());
    const wq = new Quaternion();
    headData.bone.getWorldQuaternion(wq);
    const actualFwd = localFwd.applyQuaternion(wq);
    const expectedFwd = new Vector3(0, 0, 1).applyQuaternion(new Quaternion(...solved.boneRotations['head']));
    assert.ok(degErr(actualFwd, expectedFwd) < 1, `Head pitch mismatch: ${actualFwd.toArray()} vs ${expectedFwd.toArray()}`);
    assert.ok(actualFwd.y < -0.2 && Math.abs(actualFwd.x) < 0.05, `Head must pitch down, not roll sideways: ${actualFwd.toArray()}`);
  }

  // 8. Knee hyperextension guard: noisy Z behind hip-ankle line stays straight (zero flamingo bend!)
  {
    const w = makeBase();
    w[25] = { x: 0.1, y: 0.42, z: 0.08, visibility: 0.99, presence: 0.99 };
    const solved = solvePoseLandmarksToRig(w, { mirrored: false, worldLandmarks: w });
    applyMocapFrameToAvatar(bindPose, solved);
    root.updateMatrixWorld(true);
    const thighDir = worldBoneDir(bone('leg.upper.left'), bone('leg.lower.left'));
    const shinDir = worldBoneDir(bone('leg.lower.left'), bone('foot.left'));
    assert.ok(degErr(thighDir, shinDir) < 1, `Expected straight leg blocking hyperextension, got ${degErr(thighDir, shinDir)}°`);
  }

  // 9. 175° -> 185° back turn stays smooth (no 74° spineYaw discontinuity & no headRoll explosion!)
  {
    const rotPose = (deg) => {
      const q = new Quaternion().setFromAxisAngle(new Vector3(0, 1, 0), (deg * Math.PI) / 180);
      return makeBase().map((lm, i) => {
        const v = new Vector3(lm.x, -lm.y, -lm.z).applyQuaternion(q);
        return { x: v.x, y: -v.y + (i === 7 ? -0.02 : 0), z: -v.z, visibility: 0.99, presence: 0.99 };
      });
    };
    const s175 = solvePoseLandmarksToRig(rotPose(175), { mirrored: false, worldLandmarks: rotPose(175) });
    const s185 = solvePoseLandmarksToRig(rotPose(185), { mirrored: false, worldLandmarks: rotPose(185) });
    const q175 = new Quaternion(...s175.boneRotations['spine2']);
    const q185 = new Quaternion(...s185.boneRotations['spine2']);
    const stepDeg = (q175.angleTo(q185) * 180) / Math.PI;
    assert.ok(stepDeg < 15, `Expected ~10° smooth turn across 180°, got ${stepDeg.toFixed(1)}°`);
  }

  // 10. Both left & right hands curl PALMARLY (not dorsally) on Studio rig's unmirrored finger axes!
  {
    restoreMocapBindPose(bindPose);
    root.updateMatrixWorld(true);
    const leftFistLms = createSyntheticHandLandmarks({ handedness: 'Right', curl: 1.0, thumbCurl: 0.9 });
    const rightFistLms = createSyntheticHandLandmarks({ handedness: 'Left', curl: 1.0, thumbCurl: 0.9 });
    const handsSolved = solveHandLandmarksToRig(
      [
        { landmarks: leftFistLms, handedness: 'Right', score: 0.95 },
        { landmarks: rightFistLms, handedness: 'Left', score: 0.95 },
      ],
      { mirrored: false },
    );
    assert.deepEqual(handsSolved.trackedHands, ['left', 'right']);

    for (const side of ['left', 'right']) {
      restoreMocapBindPose(bindPose);
      root.updateMatrixWorld(true);
      const wp = (b) => { const v = new Vector3(); b.getWorldPosition(v); return v; };
      const palmFwd = wp(bone(`hand.${side}.middle.1`)).sub(wp(bone(`hand.${side}`))).normalize();
      const across = wp(bone(`hand.${side}.index.1`)).sub(wp(bone(`hand.${side}.pinky.1`))).normalize();
      const palmNormal = side === 'left'
        ? new Vector3().crossVectors(palmFwd, across).normalize()
        : new Vector3().crossVectors(across, palmFwd).normalize();

      const idx1 = bone(`hand.${side}.index.1`);
      const idx2 = idx1.children[0];
      const beforeDot = wp(idx2).sub(wp(idx1)).normalize().dot(palmNormal);
      applyMocapFrameToAvatar(
        bindPose,
        { boneRotations: handsSolved.boneRotations, coordinateSpace: 'world-canonical' },
        { applyBody: false, applyHands: true },
      );
      root.updateMatrixWorld(true);
      const afterDot = wp(idx2).sub(wp(idx1)).normalize().dot(palmNormal);
      assert.ok(
        afterDot > beforeDot + 0.5 && afterDot > 0.65,
        `Expected ${side} hand to curl PALMARLY (dot palmNormal ${beforeDot.toFixed(2)} -> ${afterDot.toFixed(2)})`,
      );
    }
  }

  // 11. buildAnimationClipFromFrames + AnimationMixer parity & hips.position track + hemisphere continuity
  {
    const w1 = makeBase();
    const w2 = makeBase();
    w2[25] = { x: 0.14, y: 0.08, z: -0.4, visibility: 0.99, presence: 0.99 };
    w2[27] = { x: 0.12, y: 0.44, z: -0.16, visibility: 0.99, presence: 0.99 };
    w2[26] = { x: -0.14, y: 0.08, z: -0.4, visibility: 0.99, presence: 0.99 };
    w2[28] = { x: -0.12, y: 0.44, z: -0.16, visibility: 0.99, presence: 0.99 };
    const s1 = solvePoseLandmarksToRig(w1, { mirrored: false, worldLandmarks: w1 });
    const s2 = solvePoseLandmarksToRig(w2, { mirrored: false, worldLandmarks: w2 });
    const frames = [
      { time: 0, boneRotations: s1.boneRotations, bonePositions: s1.bonePositions, coordinateSpace: 'world-canonical' },
      { time: 0.5, boneRotations: s2.boneRotations, bonePositions: s2.bonePositions, coordinateSpace: 'world-canonical' },
    ];
    const clip = buildAnimationClipFromFrames(frames, { name: 'StudioParity', bindPose });
    assert.ok(clip.tracks.some((t) => t.name === 'mixamorigHips.position'), 'Expected hips.position VectorKeyframeTrack');
    assert.ok(clip.tracks.some((t) => t.name === 'mixamorigLeftArm.quaternion'), 'Expected resolved LeftArm track');

    // Hemisphere continuity on every quaternion track
    for (const track of clip.tracks) {
      if (!track.name.endsWith('.quaternion')) continue;
      for (let i = 4; i < track.values.length; i += 4) {
        const dot =
          track.values[i - 4] * track.values[i]
          + track.values[i - 3] * track.values[i + 1]
          + track.values[i - 2] * track.values[i + 2]
          + track.values[i - 1] * track.values[i + 3];
        assert.ok(dot >= -1e-5, `Hemisphere discontinuity on ${track.name}: dot=${dot}`);
      }
    }

    const mixer = new AnimationMixer(root);
    const action = mixer.clipAction(clip);
    action.clampWhenFinished = true;
    action.setLoop(2200, 1); // LoopOnce so t = duration (0.5) holds frame 1 instead of wrapping to 0
    action.play();
    mixer.setTime(0.5);
    root.updateMatrixWorld(true);
    const mixerHipsY = bone('hips').position.y;
    const mixerThighDir = worldBoneDir(bone('leg.upper.left'), bone('leg.lower.left'));

    applyMocapFrameToAvatar(bindPose, frames[1]);
    root.updateMatrixWorld(true);
    assert.ok(Math.abs(mixerHipsY - bone('hips').position.y) < 1e-4, 'AnimationMixer hips.position must match direct apply');
    assert.ok(degErr(mixerThighDir, worldBoneDir(bone('leg.upper.left'), bone('leg.lower.left'))) < 0.05);
  }
});

test('presence gating rejects cropped border limbs and aspectRatio corrects 9:16 portrait 2D fallback', () => {
  const world = createWorld33Landmarks({ raiseLeftArm: true });
  const croppedNorm = createCameraSpacePose33({ raiseLeftArm: true }).map((lm, i) =>
    i === 13 || i === 15 ? { ...lm, presence: 0.1 } : { ...lm, presence: 0.95 },
  );
  const solved = solvePoseLandmarksToRig(croppedNorm, { mirrored: false, worldLandmarks: world });
  assert.equal(solved.boneRotations['arm.upper.left'], undefined, 'Low-presence limb should be omitted');
  assert.ok(solved.boneRotations['arm.upper.right'], 'High-presence limb should still be solved');

  // Portrait 9:16 video: 45° diagonal arm in true pixels has dx_norm = dy_norm / (9/16) = 1.778 * dy_norm
  const portrait = createCameraSpacePose33();
  const ar = 9 / 16;
  portrait[11] = { x: 0.5, y: 0.4, z: 0, visibility: 0.99, presence: 0.99 };
  portrait[12] = { x: 0.3, y: 0.4, z: 0, visibility: 0.99, presence: 0.99 };
  portrait[13] = { x: 0.5 + 0.1 / ar, y: 0.4 - 0.1, z: 0, visibility: 0.99, presence: 0.99 }; // true 45° up-left
  portrait[15] = { x: 0.5 + 0.2 / ar, y: 0.4 - 0.2, z: 0, visibility: 0.99, presence: 0.99 };
  const solvedPortrait = solvePoseLandmarksToRig(portrait, { mirrored: false, aspectRatio: ar });
  const dir = new Vector3(1, 0, 0).applyQuaternion(new Quaternion(...solvedPortrait.boneRotations['arm.upper.left']));
  const angleDeg = (Math.atan2(dir.y, dir.x) * 180) / Math.PI;
  assert.ok(Math.abs(angleDeg - 45) < 2, `Expected 45° arm in 9:16 portrait fallback, got ${angleDeg.toFixed(1)}°`);
});

test('postProcessMocapFrames rejects 1-2 frame spikes, bridges short gaps, keeps long gaps omitted, detects jumps, and smooths zero-phase', () => {
  const qBase = new Quaternion().setFromEuler(new Euler(0, 0, 0.2));
  const qSpike = new Quaternion().setFromEuler(new Euler(0, 2.8, 0)); // ~160° L/R swap spike
  const dt = 1 / 30;
  const raw = [];

  for (let i = 0; i < 20; i++) {
    const isJump = i >= 12 && i <= 14;
    const isShortGap = i === 7 || i === 8; // 2 frames (0.067s <= 0.25s) -> bridge!
    const boneRotations = {
      hips: [0, 0, 0, 1],
      ...(isShortGap
        ? {}
        : {
            'arm.upper.left': i === 4
              ? [qSpike.x, qSpike.y, qSpike.z, qSpike.w]
              : [qBase.x, qBase.y, qBase.z, qBase.w],
          }),
    };
    raw.push({
      time: Number((i * dt).toFixed(4)),
      boneRotations,
      bonePositions: { hips: [0, 0, 0] },
      coordinateSpace: 'world-canonical',
      rootHints: {
        hipX2d: i >= 16 ? 0.65 : 0.5,
        lowestFootY2d: isJump ? 0.72 : 0.9, // jump rises 0.18 above standing 0.90 floor!
        legLength2d: 0.36,
        mirrored: false,
        aspectRatio: 9 / 16,
      },
    });
  }

  const cleaned = postProcessMocapFrames(raw, { fps: 30, smoothing: 0.35 });
  assert.equal(cleaned.length, 20);
  // Transient rootHints stripped
  assert.equal(cleaned[0].rootHints, undefined);
  // 1-frame 160° spike at frame 4 rejected
  const q4 = new Quaternion(...cleaned[4].boneRotations['arm.upper.left']);
  assert.ok(q4.angleTo(qBase) < 0.05, `Expected 1-frame spike rejected, angleTo(qBase)=${q4.angleTo(qBase)}`);
  // Short 2-frame occlusion gap (frames 7-8) bridged via SLERP
  assert.ok(cleaned[7].boneRotations['arm.upper.left'], 'Short gap frame 7 should be interpolated');
  assert.ok(cleaned[8].boneRotations['arm.upper.left'], 'Short gap frame 8 should be interpolated');
  // Airborne jump frames 12-14 lifted cleanly above floor
  assert.ok(cleaned[13].bonePositions.hips[1] > 0.2, `Expected positive jump lift, got ${cleaned[13].bonePositions.hips[1]}`);
  // Standing frames remain grounded near 0
  assert.ok(Math.abs(cleaned[2].bonePositions.hips[1]) < 0.05);
  // Lateral shift at frames 16-19 produces positive dx
  assert.ok(cleaned[18].bonePositions.hips[0] > 0.1, `Expected lateral lunge dx > 0.1, got ${cleaned[18].bonePositions.hips[0]}`);
});

test('ChannelMapOneEuroFilter decays absent channels cleanly and QuaternionOneEuroFilter guards non-monotonic timestamps', () => {
  const bank = new ChannelMapOneEuroFilter({ minCutoff: 2.0, beta: 0.05 });
  const f1 = bank.filterMap({ jawOpen: 0.8 }, 0);
  assert.equal(f1.jawOpen, 0.8);
  // Absent channel smoothly decays toward 0 rather than leaving stale state forever
  let last = 0.8;
  for (let i = 1; i <= 15; i++) {
    const out = bank.filterMap({}, i * 0.05);
    last = out.jawOpen ?? 0;
  }
  assert.equal(last, 0, 'Absent face channel should decay to 0 and prune cleanly');

  // Non-monotonic timestamp holds previous quaternion instead of blowing up derivative
  const qf = new QuaternionOneEuroFilter({ minCutoff: 1.5, beta: 0.04 });
  const qA = new Quaternion().setFromEuler(new Euler(0.2, 0, 0));
  const qB = new Quaternion().setFromEuler(new Euler(1.2, 0, 0));
  const out1 = qf.filter(qA, 1.0);
  const outDup = qf.filter(qB, 1.0);
  assert.ok(outDup.angleTo(out1) < 1e-6, 'Duplicate timestamp should hold previous quaternion cleanly');
});

test('sampleMocapFrameAt interpolates rotations, positions, and sparse occlusion boundaries cleanly', () => {
  const q0 = new Quaternion().setFromEuler(new Euler(0, 0, 0));
  const q1 = new Quaternion().setFromEuler(new Euler(0, 0, 0.8));
  const frames = [
    {
      time: 0,
      boneRotations: { spine: [q0.x, q0.y, q0.z, q0.w] },
      bonePositions: { hips: [0, 0, 0] },
      coordinateSpace: 'world-canonical',
    },
    {
      time: 1,
      boneRotations: {
        spine: [q1.x, q1.y, q1.z, q1.w],
        'arm.upper.left': [q1.x, q1.y, q1.z, q1.w],
      },
      bonePositions: { hips: [0, -0.4, 0] },
      coordinateSpace: 'world-canonical',
    },
  ];
  const mid = sampleMocapFrameAt(frames, 0.5, false);
  assert.ok(mid);
  const midSpine = new Quaternion(...mid.boneRotations['spine']);
  const expMid = new Quaternion().setFromEuler(new Euler(0, 0, 0.4));
  assert.ok(midSpine.angleTo(expMid) < 1e-3);
  assert.ok(mid.boneRotations['arm.upper.left'], 'Sparse bone present in fB should not be dropped');
  assert.ok(Math.abs(mid.bonePositions.hips[1] - -0.2) < 1e-4);
});
