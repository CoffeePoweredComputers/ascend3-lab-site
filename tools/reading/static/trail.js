// Put the "you are here" marker, and each labmate's dot, where their share of
// the trail ends. Labmates standing together are spread sideways. (From the
// annotation bench's deck.js.)
(function () {
  const climbed = document.querySelector('.trail__gain');
  if (!climbed) return;
  const total = climbed.getTotalLength();
  const you = document.querySelector('.trail__you');
  if (you) {
    const at = climbed.getPointAtLength(total * Number(you.dataset.at));
    you.setAttribute('cx', at.x);
    you.setAttribute('cy', at.y);
    you.classList.remove('is-unplaced');
  }
  document.querySelectorAll('.mate').forEach((mate) => {
    const at = climbed.getPointAtLength(total * Number(mate.dataset.at));
    const x = at.x + Number(mate.dataset.shift) * 8;
    mate.querySelector('.mate__dot').setAttribute('cx', x);
    mate.querySelector('.mate__dot').setAttribute('cy', at.y);
    const name = mate.querySelector('.mate__name');
    name.setAttribute('x', x);
    name.setAttribute('y', at.y - 8);
    mate.classList.remove('is-unplaced');
  });
})();
