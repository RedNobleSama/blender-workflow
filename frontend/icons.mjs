import { readFileSync, writeFileSync, copyFileSync } from 'node:fs';
const names =
  'history plus settings-2 type image image-plus upload-cloud box layers-3 chevron-down sparkles wand-sparkles arrow-right arrow-up-right settings download external-link rotate-3d rotate-ccw scan move-3d axis-3d maximize-2 minimize-2 orbit grid-3x3 grid-3x2 grid-2x2 camera scan-line check circle-check x circle-alert file-box file-image file-text refresh-cw scan-eye loader-circle circle-dashed mouse-pointer-2 focus copy clock-3 dice-5 arrow-down-to-line chevrons-up-down cpu info image-off upload cloud triangle cuboid layers blend mouse component waypoints sliders-horizontal keyboard aperture activity frame minus crosshair file-up image-minus image-up network grid-2x2-plus drafting-compass workflow arrow-left circle-pause pause play square eraser brush undo-2 redo-2 eye eye-off chevron-right chevron-up chevrons-right layers-2 switch-camera clipboard-check circle-arrow-right route contrast columns-2 git-branch rotate-cw panel-bottom printer ruler scan-search maximize minimize search circle-check-big alert-triangle list-filter box-select chevrons-left-right combine shield-check scale-3d git-compare-arrows pencil-ruler palette paintbrush clipboard-list file-archive star pencil arrow-left-right hard-drive notebook-pen bookmark'.split(
    ' ',
  );
const symbols = [];
for (const id of names) {
  let svg;
  try {
    svg = readFileSync('node_modules/lucide-static/icons/' + id + '.svg', 'utf8');
  } catch {
    console.warn('not found', id);
    continue;
  }
  symbols.push(
    '<symbol id="' +
      id +
      '" viewBox="0 0 24 24">' +
      svg.slice(svg.indexOf('>\n  <') + 1, svg.lastIndexOf('</svg>')) +
      '</symbol>',
  );
}
writeFileSync(
  '../static/icons.svg',
  '<svg xmlns="http://www.w3.org/2000/svg">' + symbols.join('\n') + '</svg>',
);
copyFileSync('node_modules/lucide-static/LICENSE', '../static/lucide.LICENSE');
copyFileSync('node_modules/three/LICENSE', '../static/three.LICENSE');
