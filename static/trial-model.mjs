export const supports = { none: '无支撑', tree: '树状支撑', normal: '普通支撑', other: '其他支撑' };
export const axes = [...'XYZ'];
export const supportName = (row) =>
  row.kind === 'slice' && row.support === 'tree' ? '自动树状支撑' : supports[row.support];

export function duration(seconds) {
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  return [h && h + ' 时', (m || h) && m + ' 分', (s || (!h && !m)) && s + ' 秒']
    .filter(Boolean)
    .join(' ');
}
export function precision(n, digits = 2) {
  const step = 10 ** digits;
  return (Math.sign(n) * Math.round((Math.abs(n) + Number.EPSILON) * step)) / step;
}
export function signed(x, digits = 2) {
  const n = precision(x, digits);
  return (n > 0 ? '+' : '') + n.toFixed(digits);
}

export function errors(design, measured) {
  return measured.map((v, k) =>
    v == null
      ? null
      : {
          axis: axes[k],
          mm: precision(v - design[k], 4),
          percent: precision((100 * (v - design[k])) / design[k], 4),
        },
  );
}

export function sliceComparison(a, b, first, second) {
  if (
    [
      'machine',
      'material',
      'nozzle_mm',
      'layer_mm',
      'engine',
      'stl_sha256',
      'profile_sha256',
      'plate',
    ].some((k) => a[k] !== b[k])
  )
    return '切片配置、软件版本或模型数据不同，请结合参数比较。';
  const seconds = b.seconds - a.seconds;
  const length = precision((b.filament_mm - a.filament_mm) / 1000, 2);
  const time =
    seconds === 0 ? '时间相同' : (seconds > 0 ? '多用时 ' : '节省 ') + duration(Math.abs(seconds));
  const material =
    length === 0
      ? '用料相近'
      : (length > 0 ? '多用料 ' : '少用料 ') + Math.abs(length).toFixed(2) + ' m';
  const mass = precision(b.filament_g - a.filament_g);
  return (
    second +
    ' 相比 ' +
    first +
    ' · ' +
    time +
    ' · ' +
    material +
    (mass ? '（' + signed(mass) + ' g）' : '')
  );
}

export function sameSetup(row, estimate) {
  if (estimate?.kind !== 'slice') return false;
  const plate = (value) => (value === 'Textured PEI Plate' ? '纹理 PEI 板' : value);
  return (
    plate(row.plate) === plate(estimate.plate) &&
    ['machine', 'material', 'support', 'nozzle_mm', 'layer_mm'].every((k) => row[k] === estimate[k])
  );
}

export function usageDifference(row, book) {
  if (row.kind !== 'actual' || row.outcome !== 'finished' || !row.slice_number) return null;
  const estimate = book.entries[row.slice_number - 1];
  if (!sameSetup(row, estimate) || (row.elapsed_seconds == null && row.used_g == null)) return null;
  return {
    seconds: row.elapsed_seconds == null ? null : row.elapsed_seconds - estimate.seconds,
    grams: row.used_g == null ? null : precision(row.used_g - estimate.filament_g, 4),
  };
}

export function exported(book) {
  return {
    ...book,
    entries: book.entries.map((row) => {
      if (row.kind !== 'actual' || row.outcome !== 'finished') return row;
      const result = { ...row, deviations: errors(book.dimensions_mm, row.measured_mm) };
      const delta = usageDifference(row, book);
      if (delta) result.usage_difference = delta;
      return result;
    }),
  };
}
