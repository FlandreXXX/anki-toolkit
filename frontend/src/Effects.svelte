<script lang="ts">
  import { Button } from '$lib/components/ui/button';
  import { Switch } from '$lib/components/ui/switch';
  import NumberControl from '$lib/components/NumberControl.svelte';
  import { t, locale } from '$lib/i18n';
  import type { Profile, Band } from './bridge';
  import { BAND_RANGES, BITRATES, COMPRESSOR_RANGES, FORMATS, PROFILE_RANGES, SAMPLE_CHANNELS, SAMPLE_RATES } from './audio-validation';

  let {profile = $bindable(),defaults}: {profile: Profile; defaults: Profile} = $props();
  const synth = [
    ['speed','spSpeed',...PROFILE_RANGES.speed,.01],['tempo','spTempo',...PROFILE_RANGES.tempo,.01],
    ['pitch','spPitch',...PROFILE_RANGES.pitch,.001],
    ['expression','spExpression',...PROFILE_RANGES.expression,.01],['volume','spVolume',...PROFILE_RANGES.volume,.01],
    ['before','spBefore',...PROFILE_RANGES.before,.01],['after','spAfter',...PROFILE_RANGES.after,.01],
    ['lufs','spTarget',...PROFILE_RANGES.lufs,.1],['peak_dbtp','spPeak',...PROFILE_RANGES.peak_dbtp,.1],
  ] as const;
  const compression = [
    ['threshold','spThreshold',20*Math.log10(COMPRESSOR_RANGES.threshold[0]),0,.1,t('spDb')],
    ['ratio','spRatio',...COMPRESSOR_RANGES.ratio,.1,':1'],
    ['attack_ms','spAttack',...COMPRESSOR_RANGES.attack_ms,.01,t('spMs')],
    ['release_ms','spRelease',...COMPRESSOR_RANGES.release_ms,.01,t('spMs')],
    ['knee','spKnee',...COMPRESSOR_RANGES.knee,.01,''],['makeup','spGain',...COMPRESSOR_RANGES.makeup,.01,'×'],
  ] as const;
  const rates = SAMPLE_RATES;
  const channelOptions = SAMPLE_CHANNELS;
  const formats = FORMATS;
  const bitrates = BITRATES;
  const eqRanges = BAND_RANGES;
  let invalid = $derived(profile.eq.some(b=>
    !(b.hz>=eqRanges.hz[0] && b.hz<=eqRanges.hz[1]
      && b.hz<Math.min(profile.rate,profile.source_rate)/2
      && b.q>=eqRanges.q[0] && b.q<=eqRanges.q[1]
      && b.db>=eqRanges.db[0] && b.db<=eqRanges.db[1])));

  const frequency = (hz: number) => hz < 1000 ? hz+' '+t('spHz') : (hz/1000).toLocaleString(locale)+' '+t('spKHz');
  let graph = $derived(response(profile.eq,profile.rate));

  // Амплитудная характеристика каскада пиковых фильтров FFmpeg equalizer после ресемплинга.
  function response(bands: Band[],rate: number) {
    const top = Math.min(20000,rate/2);
    const x = (hz: number) => 100*Math.log(hz/20)/Math.log(top/20);
    const ticks = [20,100,1000,top<20000?5000:10000,top].map(hz=>({hz,x:x(hz)}));
    const grid = Array.from({length:401},(_,i)=>20*(top/20)**(i/400));
    const frequencies = grid.concat(bands.map(b=>b.hz)).sort((a,b)=>a-b);
    const points = frequencies.map(hz=>{
      const w = 2*Math.PI*hz/rate;
      return bands.reduce((db,b)=>{
        const center = 2*Math.PI*b.hz/rate;
        const alpha = Math.sin(center)/(2*b.q);
        const gain = 10**(b.db/40);
        const real = Math.cos(w)-Math.cos(center);
        const imag = Math.sin(w)*alpha;
        return db + 10*Math.log10((real**2+(imag*gain)**2)/(real**2+(imag/gain)**2));
      },0);
    });
    const limit = Math.ceil(Math.max(6,...points.map(Math.abs)));
    return {limit,ticks,line:points.map((y,i)=>x(frequencies[i])+','+(50-50*y/limit)).join(' ')};
  }
</script>

{#snippet controls(begin:number,end:number)}
  {#each synth.slice(begin,end) as [key,title,low,high,step] (key)}
    <div class="control"><span>{t(title)}</span>
      <NumberControl id={'audio-'+key} label={t(title)} range={[low,high]} {step}
        unit={key==='before'||key==='after'?t('spSeconds'):key==='lufs'?'LUFS':key==='peak_dbtp'?'dBTP':''} bind:value={profile[key]}/>
    </div>
  {/each}
{/snippet}
{#snippet signal(rate:'rate'|'source_rate',channels:'channels'|'source_channels')}
  <label>{t('spRate')}<select bind:value={profile[rate]} data-field={rate}>{#each rates as hz (hz)}<option value={hz}>{frequency(hz)}</option>{/each}</select></label>
  <label>{t('spChannels')}<select bind:value={profile[channels]} data-field={channels}>{#each channelOptions as value (value)}<option value={value}>{t(value===1?'spMono':'spStereo')}</option>{/each}</select></label>
{/snippet}
{#snippet compressor(begin:number,end:number)}
  {#each compression.slice(begin,end) as [key,title,low,high,step,unit] (key)}
    {#if profile.compressor}
      <div class="control"><span>{t(title)}</span>
        <NumberControl id={'audio-'+key} label={t(title)} range={[low,high]} {step} {unit}
          bind:value={()=>key==='threshold'?Math.max(low,Number((20*Math.log10(profile.compressor!.threshold)).toFixed(2))):profile.compressor![key],
            v=>profile.compressor![key]=key==='threshold'?Math.max(1/1024,10**(v/20)):v}/>
      </div>
    {/if}
  {/each}
{/snippet}

<section data-effects="synth">
  <h2>{t('spSynth')}</h2>
  <div>{@render controls(0,5)}</div>
  <details><summary>{t('spSignal')}</summary>
    {@render controls(5,7)}
    <div class="fields">{@render signal('source_rate','source_channels')}</div>
  </details>
</section>
<section data-effects="dsp">
  <h2>{t('spDsp')}</h2>
  <div class="row justify-between"><strong>{t('spNormalize')}</strong><Switch aria-label={t('spNormalize')} bind:checked={profile.normalize}/></div>
  {#if profile.normalize}<div>{@render controls(7,9)}</div>{/if}
  <div class="row justify-between border-border border-t pt-3"><strong>{t('spEq')}</strong>
    <Switch aria-label={t('spEq')} checked={!!profile.eq.length} onCheckedChange={v=>profile.eq=v?$state.snapshot(defaults.eq):[]}/>
  </div>
  {#if profile.eq.length}
    {#if invalid}<p class="notice error">{t('spInvalid')}</p>
    {:else}
      <div class="chart bg-background text-meta rounded-lg p-3 tabular-nums">
        <p>{t('spSampleRate')} · {frequency(profile.rate)}</p>
        <div class="relative mt-3 mb-6 ml-14 h-24">
          {#each [graph.limit,0,-graph.limit] as gain,i (i)}
            <span class="absolute right-full mr-2 -translate-y-1/2 whitespace-nowrap" style:top={i*50+'%'}>{gain>0?'+':''}{gain} {t('spDb')}</span>
          {/each}
          <svg role="img" aria-label={t('spEq')} viewBox="0 0 100 100" preserveAspectRatio="none" class="h-full w-full overflow-visible">
            <path d="M0 0H100 M0 100H100" stroke="var(--border)" vector-effect="non-scaling-stroke"/>
            {#each graph.ticks as tick (tick.hz)}
              <path d={'M'+tick.x+' 0V100'} stroke="var(--border)" vector-effect="non-scaling-stroke"/>
            {/each}
            <path d="M0 50H100" stroke="var(--muted-foreground)" vector-effect="non-scaling-stroke"/>
            <polyline points={graph.line} fill="none" stroke="var(--primary)" stroke-width="2" vector-effect="non-scaling-stroke" data-eq-curve data-eq-limit={graph.limit} data-eq-top={Math.min(20000,profile.rate/2)}/>
          </svg>
          {#each graph.ticks as tick,i (tick.hz)}
            <span class={['absolute top-full mt-1 whitespace-nowrap',i===0?'':i===graph.ticks.length-1?'-translate-x-full':'-translate-x-1/2',{minor:i===1 || i===3}]} style:left={tick.x+'%'}>{frequency(tick.hz)}</span>
          {/each}
        </div>
      </div>
    {/if}
    {#each profile.eq as band,i (i)}
      <div class="band" data-band-row={i+1}>
        <label>{t('spHz')}<input type="number" min={eqRanges.hz[0]} max={eqRanges.hz[1]} step="any" bind:value={band.hz} data-band="hz"/></label>
        <label>{t('spDb')}<input type="number" min={eqRanges.db[0]} max={eqRanges.db[1]} step="any" bind:value={band.db} data-band="db"/></label>
        <label>Q<input type="number" min={eqRanges.q[0]} max={eqRanges.q[1]} step="any" bind:value={band.q} data-band="q"/></label>
        <Button size="sm" variant="ghost" aria-label={t('delete')+' '+(i+1)} onclick={()=>profile.eq.splice(i,1)}>×</Button>
      </div>
    {/each}
    <div><Button size="sm" variant="outline" onclick={()=>profile.eq.push({hz:1000,db:0,q:1})}>{t('spAddBand')}</Button></div>
  {/if}
  <div class="row justify-between border-border border-t pt-3"><strong>{t('spComp')}</strong>
    <Switch aria-label={t('spComp')} checked={!!profile.compressor} onCheckedChange={v=>profile.compressor=v?$state.snapshot(defaults.compressor):null}/>
  </div>
  {#if profile.compressor}
    <div>{@render compressor(0,2)}</div>
    <details><summary>{t('spAdvanced')}</summary>{@render compressor(2,6)}</details>
  {/if}
</section>
<section data-effects="output">
  <h2>{t('spFileFormat')}</h2>
  <div class="fields">
    <label>{t('spFormat')}<select bind:value={profile.format} data-field="format">{#each formats as format (format)}<option value={format}>{format.toUpperCase()}</option>{/each}</select></label>
    {@render signal('rate','channels')}
    {#if profile.format==='mp3'}
      <label>{t('spBitrate')}<select bind:value={profile.kbps} data-field="kbps">{#each bitrates as n (n)}<option value={n}>{n} {t('spKbps')}</option>{/each}</select></label>
    {/if}
  </div>
</section>
<style>
  .chart {container-type:inline-size}
  @container(max-width:720px){.minor{display:none}}
  .control {display:grid;grid-template-columns: minmax(110px, 26%) 1fr;align-items:center;gap:12px;padding:6px 0}
  .control + .control {border-top:1px solid var(--border)}
  .band {display:grid;grid-template-columns: repeat(3,minmax(0,1fr)) auto;gap:8px;align-items:end}
  .band label {display:grid;gap:4px}
  @media(max-width:580px){.control{grid-template-columns:1fr;gap:4px}}
</style>
