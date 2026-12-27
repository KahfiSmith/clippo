import type { components } from './api/schema';

export const animotion = {
  effect: 'animotion',
  font_id: 'builtin-fredoka-bold',
  fill: '#FFF9ED',
  active: '#FF704D',
  stroke: '#1E1B18',
  stroke_width: 6,
  size: 42,
  y: .732,
  background_opacity: 0,
  max_words: 4
} satisfies Partial<components['schemas']['CaptionStyle']>;

export const singleWordPop = {
  effect: 'single-word-pop',
  y: .5
} satisfies Partial<components['schemas']['CaptionStyle']>;
