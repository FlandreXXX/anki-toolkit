<script lang="ts">
  import type { Config, Tone } from './bridge';

  let {
    morae, tones, following, onTone, mini = false, appearance, enabled = true,
  }: {
    morae: string[];
    tones: (Tone | null)[];
    following: Tone | null;
    onTone?: (index: number, tone: Tone) => void;
    mini?: boolean;
    appearance?: Config['display'];
    enabled?: boolean;
  } = $props();

  const rows: { tone: Tone; text: string }[] = [
    { tone: 'H', text: 'Высокий' }, { tone: 'L', text: 'Низкий' },
  ];
  const step = $derived(mini ? 12 : Math.max(54, Math.ceil(56 * (appearance?.font_scale ?? 1))));
  const height = $derived(mini ? 28 : 70);
  const levels = $derived([...tones, following]);
  const x = (index: number) => index * step + step / 2;
  const y = (tone: Tone) => tone === 'H' ? height / 4 : height * 3 / 4;
  const eligible = $derived(enabled && morae.length > 0);
  const followingLabel = $derived(following === 'H' ? 'высокий' : following === 'L' ? 'низкий' : 'неизвестен');
</script>

<div class:mini class="graph-scroll" role={onTone ? 'group' : undefined}
  aria-label={onTone ? 'График тонов' : undefined}
  style:--graph-high={appearance?.high_tone_color ?? '#f06292'}
  style:--graph-low={appearance?.low_tone_color ?? '#42a5f5'}
  style:--graph-outline={appearance ? appearance.outline_width + 'px' : '0px'}
  style:--graph-radius={appearance ? appearance.corner_radius + 'px' : '0px'}
  style:--graph-padding={appearance ? appearance.padding + 'px' : '0px'}
  style:--graph-scale={appearance?.font_scale ?? 1}>
  <div class="graph-inner">
    {#if eligible && !mini}
      <div class="levels" aria-hidden="true">
        {#each rows as row}<span>{row.text}</span>{/each}
      </div>
    {/if}
    <div class="graph" style:--step={step + 'px'} style:--columns={morae.length + 1}>
      {#if eligible}
        <div class="plot" style:height={height + 'px'} data-testid="tone-plot">
          <svg width={step * levels.length} {height} aria-hidden="true">
            {#each levels as tone, i}
              {@const next = levels[i + 1]}
              {#if tone && next}
                <line x1={x(i)} y1={y(tone)} x2={x(i + 1)} y2={y(next)}
                  class:following={i + 1 === morae.length} />
              {/if}
            {/each}
            {#if !onTone}
              {#each levels as tone, i}
                {#if tone}
                  <circle cx={x(i)} cy={y(tone)} r={mini ? 3 : 5}
                    class:high={tone === 'H'} class:following={i === morae.length} />
                {/if}
              {/each}
            {/if}
          </svg>
          {#if onTone}
            {#each rows as row}
              <div class="point-row">
                {#each morae as mora, i}
                  <button type="button" class="tone-point" class:high={row.tone === 'H'}
                    aria-label={`${i + 1}. ${mora} — ${row.text.toLowerCase()}`}
                    aria-pressed={tones[i] === row.tone} onclick={() => onTone?.(i, row.tone)}>
                    <span></span>
                  </button>
                {/each}
                {#if following === row.tone}
                  <span class="following-point" class:high={row.tone === 'H'}></span>
                {/if}
              </div>
            {/each}
          {/if}
        </div>
      {/if}
      {#if !mini}
        <div class="morae">
          {#each morae as mora}<span lang="ja">{mora}</span>{/each}
          {#if eligible}<small>после<br>слова</small>{/if}
        </div>
      {/if}
    </div>
  </div>
  {#if eligible && !mini && !onTone}<p class="following-caption">После слова — {followingLabel}</p>{/if}
</div>
