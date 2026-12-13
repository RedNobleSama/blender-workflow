import assert from 'node:assert/strict';
import {
  roots,
  groupsFor,
  searchGroups,
  lineage,
  tagCloud,
  splitTags,
  storage,
  completed,
  available,
  thumbnail,
  dimensions,
  missing,
  label,
  origin,
  bundle,
} from '../static/assets-model.mjs';

const sample = (id, parent, created, extra = {}) => ({
  id,
  parent,
  created,
  title: 'toy',
  status: 'done',
  options: { mode: 'tripo', prompt: 'little fox', provider: 'local', seed: 31 },
  files: ['model.glb', 'model.blend', 'preview.png'],
  size_bytes: 40,
  file_sizes: { 'model.glb': 10, 'model.blend': 20, 'preview.png': 8 },
  annotation: { tags: [] },
  ...extra,
});
const root = sample('a', '', 1, { canvas_name: '我的狐狸' });
const ready = sample('b', 'a', 2, {
  annotation: { name: '上色版', tags: ['试印', 'PLA Basic'], favorite: true, note: '橙色' },
  dimensions_mm: [30, 12.503, 80],
  options: { mode: 'finish' },
  files: ['model.glb', 'model.3mf', 'model.blend'],
  file_sizes: { 'model.glb': 12, 'model.3mf': 10, 'model.blend': 21 },
  size_bytes: 46,
});
const interrupted = sample('c', 'b', 3, {
  status: 'cancelled',
  files: ['raw.ply'],
  size_bytes: 6,
  file_sizes: { 'raw.ply': 5 },
});
const alt = sample('d', 'a', 4, {
  status: 'review',
  files: ['source.png'],
  size_bytes: 4,
  file_sizes: { 'source.png': 4 },
});
const other = sample('e', '', 5, {
  options: { mode: 'hull' },
  annotation: { name: '座', tags: ['pla basic'] },
});
const jobs = [alt, ready, other, interrupted, root];
const map = (xs) => roots(new Map(xs.map((j) => [j.id, j])));
const family = map(jobs);
assert.deepEqual(
  jobs.map((j) => family.get(j.id)),
  ['a', 'a', 'e', 'a', 'a'],
);
const groups = groupsFor(jobs, family);
assert.equal(groups.length, 2);
assert.equal(groups[0].root, other);
assert.equal(groups[1].cover, ready);
assert.equal(groups[1].pending, alt);
assert.deepEqual(groups[1].models, [ready, root]);
assert.equal(groups[1].prints, 1);
assert.equal(groups[1].source, 'local');
assert.deepEqual(groups[1].storage, {
  total: 96,
  values: { design: 71, input: 9, print: 10, other: 6 },
});
assert.deepEqual(storage([]), { total: 0, values: { design: 0, input: 0, print: 0, other: 0 } });
assert.equal(label(interrupted, root), '我的狐狸');
assert.equal(label(ready, root), '上色版');
assert.equal(origin(other), 'views');
assert.equal(origin({ ...other, options: { prompt: 'cat', provider: 'colab' } }), 'cloud');
assert.equal(origin({ ...other, options: { mode: 'mesh' } }), 'mesh');
assert.equal(dimensions(ready), '30 × 12.5 × 80 mm');
assert.equal(dimensions({ ...ready, dimensions_mm: [1, 2, null] }), '');
assert.deepEqual(
  lineage(groups[1]).map((x) => [x.job.id, x.depth]),
  [
    ['a', 0],
    ['b', 1],
    ['c', 2],
    ['d', 1],
  ],
);
assert.deepEqual(
  tagCloud(jobs).map((x) => [x.key, x.count]),
  [
    ['pla basic', 2],
    ['试印', 1],
  ],
);
assert.deepEqual(splitTags(' 小熊、PLA Basic，0.4 mm, ,test '), [
  '小熊',
  'PLA Basic',
  '0.4 mm',
  'test',
]);
assert.equal(
  searchGroups(groups, { state: 'print', tag: 'pla basic', query: '上色 橙色 80' })[0].cover,
  ready,
);
assert.equal(searchGroups(groups, { state: 'review', tag: 'pla basic' }).length, 0);
assert.equal(searchGroups(groups, { state: 'star', source: 'views' }).length, 0);
assert.equal(searchGroups(groups, { state: 'print', source: 'local' }).length, 1);
assert.equal(searchGroups(groups, { state: 'review' })[0].cover, alt);
assert.equal(searchGroups(groups, { query: '３１ fox', state: 'model' })[0].cover, root);
assert.equal(searchGroups(groups, { order: 'size' })[0].id, 'a');
assert.equal(searchGroups(groups, { order: 'versions' })[0].id, 'a');
assert.equal(thumbnail(alt), 'source.png');
assert.equal(thumbnail(interrupted), undefined);
assert(bundle(ready) && completed(ready) && !missing(ready));
const absent = { ...ready, file_sizes: { 'model.glb': 12 } };
assert(!bundle(absent) && completed(absent) && missing(absent) && !available(absent, 'model.3mf'));
assert(!completed({ ...ready, file_sizes: {} }));
// A missing parent must not merge unrelated jobs. Cycles cannot hang history.
const bad = [
  sample('o', 'z', 1),
  sample('x', 'y', 2),
  sample('y', 'x', 3),
  sample('w', 'x', 4),
  sample('p', 'z', 5),
];
for (const entries of [bad, [...bad].reverse()]) {
  const result = map(entries);
  assert.equal(result.get('o'), 'z');
  assert.equal(result.get('p'), 'z');
  assert.equal(result.get('w'), 'x');
  const sets = groupsFor(entries, result);
  assert.equal(sets.length, 2);
  assert.equal(sets[0].source, 'other');
  assert.deepEqual(sets.flatMap((g) => lineage(g).map((x) => x.job.id)).sort(), [
    'o',
    'p',
    'w',
    'x',
    'y',
  ]);
}
const many = Array.from({ length: 12000 }, (_, i) => ({
  id: String(i + 1),
  parent: i ? String(i) : '',
})).reverse();
assert.equal(map(many).get('12000'), '1');
assert.equal(lineage({ id: '1', versions: many }).at(-1).depth, 11999);
