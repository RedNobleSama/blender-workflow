// Run without a browser or installed UI dependencies.
import assert from 'node:assert/strict';
import {
  presets,
  library,
  routing,
  changeInput,
  wire,
  changeMode,
  invalid,
  problem,
  requestPlan,
  portable,
  readTemplate,
  isReuse,
} from '../static/graph-model.mjs';

const expected = {
  text: ['generate', 'cutout', 'reconstruct', 'blender'],
  penguin: ['generate', 'cutout', 'reconstruct', 'blender', 'refine'],
  quick: ['source', 'cutout', 'blender'],
  gallery: ['generate'],
  review: ['source', 'cutout', 'reconstruct', 'blender'],
  views: ['views', 'hull', 'blender', 'refine'],
  mesh: ['mesh', 'blender', 'refine'],
};
for (const k of Object.keys(library)) {
  const p = presets(k);
  assert.equal(invalid(p, true), '');
  const stages = routing(p);
  assert.deepEqual(stages, expected[k]);
  const pos = Object.fromEntries(stages.map((key, i) => [key, [i * 240, 10 - i * 12]]));
  const saved = portable(p, library[k].name, pos, true);
  const copy = readTemplate(JSON.parse(JSON.stringify(saved)));
  assert.deepEqual(copy.settings, p);
  assert.deepEqual(copy.positions, pos);
  copy.settings.fill = 57;
  copy.positions[stages[0]][0] = 10;
  assert.equal(saved.settings.fill, 85);
  assert.equal(saved.positions[stages[0]][0], 0);
}
const typed = presets('text');
assert.throws(() => requestPlan(typed, {}, '', {}), /提示词/);
Object.assign(typed, {
  prompt: 'example',
  negative: 'extra',
  seed: '0',
  fill: 92,
  reconstruction: 'colab',
});
wire(typed, 'cutout', 'blender');
assert.equal(typed.reconstruction, 'local');
wire(typed, 'blender', 'refine');
assert.deepEqual(routing(typed), ['generate', 'cutout', 'blender', 'refine']);
assert.throws(() => wire(typed, 'generate', 'blender'), /无法连接/);
assert.throws(() => wire(typed, 'blender', 'cutout'), /无法连接/);
const local = requestPlan(typed, {}, ' quick ', { generate: [-18, 34], reconstruct: [50, 50] });
assert.equal(local.path, '/api/jobs');
assert.equal(local.fields.mode, 'quick');
assert.equal(local.fields.fill, 92);
assert.equal(local.fields.seed, '0');
assert(!('engine' in local.fields || 'cfg' in local.fields || 'resolution' in local.fields));
assert.deepEqual(JSON.parse(local.fields.canvas), {
  version: 1,
  name: 'quick',
  positions: { generate: [-18, 34] },
  handoff: { mm: 80, axis: 'max', pose: 'upright', wall: 1, package: true },
});
wire(typed, 'cutout', 'reconstruct');
Object.assign(typed, { provider: 'colab', steps: 66, engine: 'sd15', cfg: 4.5 });
const cloud = requestPlan(typed, {}, '', {}).fields;
assert.equal(cloud.engine, 'sd15');
assert.equal(cloud.cfg, 4.5);
assert.equal(cloud.steps, 66);
const saved = portable(typed, 'small', { generate: [35, 70] });
assert.equal(saved.settings.prompt, '');
assert.equal(saved.settings.negative, '');
assert.equal(portable(typed, 'private', {}, true).settings.prompt, 'example');
const malformed = [
  null,
  [],
  {},
  { ...saved, version: 2 },
  { ...saved, name: ' ' },
  { ...saved, name: 'x\n' },
  { ...saved, name: 'a\u200bb' },
  { ...saved, source: 'source.png' },
  { ...saved, plan: [] },
  { ...saved, positions: { print: [1, 2] } },
  { ...saved, positions: { blender: [0, 6001] } },
  { ...saved, positions: { blender: [1.1, 12] } },
  ...[
    { input: 'reference' },
    { seed: 42 },
    { seed: '4294967296' },
    { seed: '5e2' },
    { prompt: 'x'.repeat(401) },
    { fill: 96 },
    { mm: null },
    { wall: 0 },
    { cfg: 21 },
    { steps: 101 },
    { style: 1 },
    { resolution: 512 },
    { candidates: 2 },
    { package: 1 },
    { review: true, reconstruction: 'colab' },
    { provider: 'elsewhere' },
    { file: 'sample.ply' },
    { start: 'blender' },
  ].map((over) => ({ ...saved, settings: { ...saved.settings, ...over } })),
];
for (const t of malformed) assert.throws(() => readTemplate(t));
changeInput(typed, 'image');
assert.equal(typed.provider, 'local');
assert.equal(typed.steps, 6);
assert.match(problem(typed, {}), /选择图片/);
const file = { name: 'local-only.png' };
const upload = requestPlan(typed, { file }, '', {}).fields;
assert.equal(upload.image, file);
assert(!('prompt' in upload || 'seed' in upload));
changeInput(typed, 'mesh');
assert.throws(() => changeMode(typed, 'quick'));
assert.deepEqual(Object.keys(requestPlan(typed, { file }, '', {}).fields).sort(), [
  'canvas',
  'mesh',
  'mode',
]);
changeInput(typed, 'views');
const views = requestPlan(typed, {}, '', {});
assert.deepEqual(Object.keys(views).sort(), ['layout', 'resolution']);
assert.equal(views.resolution, 128);
const gallery = { ...presets('gallery'), prompt: 'toy' };
assert.equal(requestPlan(gallery, {}, '', {}).fields.candidates, 3);
wire(gallery, 'generate', 'cutout');
assert.equal(gallery.candidates, 1);
assert.equal(gallery.mode, 'tripo');

const job = {
  id: 'previous',
  options: { mode: 'tripo' },
  status: 'done',
  files: ['source.png', 'cutout.png', 'raw.ply'],
};
for (const [input, key, start] of [
  ['reference', 'source', 'cutout'],
  ['matte', 'cutout', 'reconstruct'],
  ['raw', 'reconstruct', 'blender'],
]) {
  const p = {
    ...presets('text'),
    input,
    mode: input === 'raw' ? 'mesh' : 'tripo',
    prompt: 'unused',
  };
  assert(isReuse(p, key));
  assert.match(problem(p, { job: { ...job, status: 'running' } }), /已有/);
  assert.match(problem(p, { job: { ...job, files: [] } }), /已有/);
  const plan = requestPlan(p, { job }, 'branch', { [key]: [0, 0] });
  assert.equal(plan.path, '/api/jobs/previous/continue');
  assert.equal(plan.fields.start, start);
  assert(!('prompt' in plan.fields));
  if (input === 'raw') assert.deepEqual(Object.keys(plan.fields).sort(), ['canvas', 'start']);
  if (input === 'matte') {
    changeMode(p, 'quick');
    assert.equal(requestPlan(p, { job }, '', {}).fields.start, 'blender');
  }
  const portableBranch = portable(p, 'branch', {}, true);
  assert.equal(portableBranch.settings.input, input === 'raw' ? 'mesh' : 'image');
  assert.equal(portableBranch.settings.prompt, '');
  assert(!JSON.stringify(portableBranch).includes(job.id));
  assert(problem(portableBranch.settings, {}));
}
const ref = { ...presets('review'), input: 'reference' };
const batch = {
  ...job,
  options: { mode: 'image', candidates: 3 },
  files: ['source.png', 'candidate-2.png'],
};
assert.match(problem(ref, { job: batch }), /候选图/);
const choice = { file: 'candidate-2.png', index: 2 };
const plan = requestPlan(ref, { job: batch, choice }, '', {});
assert.equal(plan.fields.candidate, 2);
assert.equal(plan.fields.review, 1);
assert.equal(
  requestPlan({ ...ref, review: false, reconstruction: 'colab' }, { job: batch, choice }, '', {})
    .fields.reconstruction,
  'colab',
);
