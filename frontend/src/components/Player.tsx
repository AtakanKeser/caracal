import { useEffect, useState, type CSSProperties, type RefObject } from 'react'
import type { AppleMusicStatus } from '../hooks/useAppleMusicPlayer'
import { useArtworkColor } from '../hooks/useArtworkColor'
import { appleMusicLink, formatTime } from '../lib/format'
import { beatSeconds } from '../lib/motion'
import type { Media, PlaybackMode, PlayerKind, PlayerState } from '../lib/playback'
import type { QueueItem } from '../types'
import { CaracalMark } from './CaracalMark'
import { CaracalMascot, type MascotMood } from './CaracalMascot'
import { Equaliser, HeartBurst, TailSpinner } from './Decor'
import {
  ExternalLinkIcon,
  HeartIcon,
  MusicNoteIcon,
  NextIcon,
  PauseIcon,
  PlayIcon,
  RefreshIcon,
  ThumbsDownIcon,
  VolumeIcon,
  VolumeMutedIcon,
} from './Icons'

export interface SourceAvailability {
  /** The server resolves YouTube videos ("Full video" mode). */
  youtube: boolean
  /** MusicKit is connected and authorised. */
  apple: boolean
}

interface PlayerProps {
  /** Host for the YouTube iframe; only mounted in video mode. */
  containerRef: RefObject<HTMLDivElement | null>
  item: QueueItem | null
  media: Media | null
  /** The effective playback mode (drives the segmented control). */
  mode: PlaybackMode
  /** Which player carries the sound for this item. */
  playerKind: PlayerKind
  sources: SourceAvailability
  /** The server offers Apple Music: show the connect button until it is connected. */
  appleConfigured: boolean
  appleStatus: AppleMusicStatus
  affiliateToken: string | null
  queueLoaded: boolean
  queueLoading: boolean
  playerError: string | null
  state: PlayerState
  /** Autoplay was blocked by the browser; show a big play affordance. */
  blocked: boolean
  /** The video started silently so it could start at all; one touch brings the sound back. */
  autoMuted: boolean
  currentTime: number
  duration: number
  volume: number
  muted: boolean
  liked: boolean
  /** The DJ chat is waiting for a reply: the mascot thinks along. */
  chatBusy: boolean
  /** Bumped on every dislike (button, key or chat command) so the card can shake. */
  dislikeTick: number
  onModeChange: (mode: PlaybackMode) => void
  onConnectApple: () => void
  onTogglePlay: () => void
  onPlay: () => void
  onNext: () => void
  onLike: () => void
  onDislike: () => void
  onSeek: (seconds: number) => void
  onVolume: (volume: number) => void
  onToggleMute: () => void
  onRefill: () => void
}

const MAX_GENRE_CHIPS = 5
/** How long the mascot stays happy after a like. */
const HAPPY_MS = 1200
const SHAKE_MS = 450
const BURST_MS = 900

/** Rounded square, starting top-centre and running clockwise, for the progress ring. */
const RING_PATH = 'M50 0 H94 A6 6 0 0 1 100 6 V94 A6 6 0 0 1 94 100 H6 A6 6 0 0 1 0 94 V6 A6 6 0 0 1 6 0 Z'

interface ModeOption {
  mode: PlaybackMode
  label: string
  title: string
}

function modeOptions(sources: SourceAvailability): ModeOption[] {
  const options: ModeOption[] = [{ mode: 'preview', label: 'Preview', title: '30-second clips, works everywhere' }]
  if (sources.youtube) options.push({ mode: 'youtube', label: 'Full video', title: 'The full song as a YouTube video' })
  if (sources.apple) options.push({ mode: 'apple', label: 'Apple Music', title: 'Full songs with your Apple Music subscription' })
  return options
}

interface CoverSnapshot {
  key: string | null
  url: string | null
}

interface Ghost {
  url: string
  seq: number
}

export function Player(props: PlayerProps) {
  const {
    containerRef,
    item,
    media,
    mode,
    playerKind,
    sources,
    appleConfigured,
    appleStatus,
    affiliateToken,
    queueLoaded,
    queueLoading,
    playerError,
    state,
    blocked,
    autoMuted,
    currentTime,
    duration,
    volume,
    muted,
    liked,
    chatBusy,
    dislikeTick,
    onModeChange,
    onConnectApple,
    onTogglePlay,
    onPlay,
    onNext,
    onLike,
    onDislike,
    onSeek,
    onVolume,
    onToggleMute,
    onRefill,
  } = props

  const playing = state === 'playing' || state === 'buffering'
  const safeDuration = duration > 0 ? duration : 0
  const clampedTime = Math.min(currentTime, safeDuration || currentTime)
  const progressPct = safeDuration > 0 ? (clampedTime / safeDuration) * 100 : 0
  const progressStyle = { '--p': `${progressPct}%` } as CSSProperties
  const volumeStyle = { '--p': `${muted ? 0 : volume}%` } as CSSProperties
  const hasControls = item !== null
  const videoMode = mode === 'youtube'
  const preview = media?.kind === 'preview' ? media.preview : null
  const artwork = preview?.artwork_url ?? null
  const appleUrl = preview?.apple_url ? appleMusicLink(preview.apple_url, affiliateToken) : null
  const options = modeOptions(sources)
  const activeIndex = Math.max(
    0,
    options.findIndex((option) => option.mode === mode),
  )
  const segmentedStyle = { '--n': options.length, '--i': activeIndex } as CSSProperties

  const tempo = item?.track.features.tempo ?? null
  const energy = item?.track.features.energy ?? null

  // Glow colour sampled from the artwork; the accent stands in until it is known.
  const glow = useArtworkColor(artwork)
  const stageStyle = {
    '--glow': glow ?? 'var(--accent)',
    '--beat': `${beatSeconds(tempo).toFixed(3)}s`,
  } as CSSProperties

  // --- Micro-interactions -------------------------------------------------------------------

  // A like (button, key or chat) flips `liked`: burst hearts and make the mascot happy.
  const [burst, setBurst] = useState(0)
  const [happy, setHappy] = useState(false)
  const [seenLiked, setSeenLiked] = useState(liked)
  if (liked !== seenLiked) {
    setSeenLiked(liked)
    if (liked) {
      setBurst((n) => n + 1)
      setHappy(true)
    }
  }
  useEffect(() => {
    if (!happy) return
    const timer = window.setTimeout(() => setHappy(false), HAPPY_MS)
    return () => window.clearTimeout(timer)
  }, [happy])
  useEffect(() => {
    if (burst === 0) return
    const timer = window.setTimeout(() => setBurst(0), BURST_MS)
    return () => window.clearTimeout(timer)
  }, [burst])

  // A dislike shakes the card briefly.
  const [shaking, setShaking] = useState(false)
  const [seenDislike, setSeenDislike] = useState(dislikeTick)
  if (dislikeTick !== seenDislike) {
    setSeenDislike(dislikeTick)
    setShaking(true)
  }
  useEffect(() => {
    if (!shaking) return
    const timer = window.setTimeout(() => setShaking(false), SHAKE_MS)
    return () => window.clearTimeout(timer)
  }, [shaking])

  // When the track changes, the old cover slides out left while the new one slides in.
  const coverKey = item ? item.track.id : null
  const [ghost, setGhost] = useState<Ghost | null>(null)
  const [cover, setCover] = useState<CoverSnapshot>({ key: coverKey, url: artwork })
  if (cover.key !== coverKey || cover.url !== artwork) {
    if (cover.key !== coverKey && cover.key !== null && cover.url) {
      const leaving = cover.url
      setGhost((prev) => ({ url: leaving, seq: (prev?.seq ?? 0) + 1 }))
    }
    setCover({ key: coverKey, url: artwork })
  }

  let mood: MascotMood = 'idle'
  if (happy) mood = 'happy'
  else if (chatBusy) mood = 'thinking'
  else if (playing) mood = 'listening'
  else if (item && (state === 'paused' || blocked)) mood = 'sleepy'

  // --- Overlays -----------------------------------------------------------------------------

  let overlay: string | null = null
  let overlayBusy = false
  if (videoMode && playerError) overlay = playerError
  else if (!queueLoaded || queueLoading) {
    overlay = 'Warming up the turntable…'
    overlayBusy = true
  } else if (!item) overlay = 'Nothing queued'
  else if (!media) {
    overlay = videoMode ? 'Finding a video…' : 'Finding a preview…'
    overlayBusy = true
  }

  const blockedOverlay = !overlay && blocked && (
    <div className="stage__overlay stage__overlay--blocked">
      <button type="button" className="btn btn--primary btn--big" onClick={onPlay} aria-label="Start playback">
        <PlayIcon size={28} />
        Tap to play
      </button>
      <span className="stage__hint">Your browser paused autoplay until you press play once.</span>
    </div>
  )

  const mutedOverlay = !overlay && !blocked && autoMuted && (
    <button type="button" className="stage__unmute" onClick={onPlay}>
      <VolumeMutedIcon />
      Playing without sound — tap to turn it on
    </button>
  )

  const messageOverlay = overlay && (
    <div className="stage__overlay">
      {overlayBusy && <TailSpinner size={30} />}
      <span>{overlay}</span>
      {queueLoaded && !queueLoading && !item && (
        <button type="button" className="btn btn--sm" onClick={onRefill}>
          <RefreshIcon />
          Get more picks
        </button>
      )}
    </div>
  )

  let sourcePill: string | null = null
  if (media && !videoMode) sourcePill = playerKind === 'apple' ? 'Apple Music · full song' : '30 s preview'

  const cardClass = ['card', 'player']
  if (shaking) cardClass.push('is-shaking')
  const stageClass = ['stage', 'artwork']
  if (playing) stageClass.push('is-playing')

  return (
    <section className={cardClass.join(' ')} aria-label="Now playing">
      {videoMode ? (
        <div className="stage video">
          <div className="video__frame" ref={containerRef} />
          {blockedOverlay}
          {mutedOverlay}
          {messageOverlay}
        </div>
      ) : (
        <div className={stageClass.join(' ')} style={stageStyle}>
          {artwork && <img className="artwork__backdrop" src={artwork} alt="" aria-hidden="true" />}
          <div className="artwork__glow" aria-hidden="true" />
          {ghost && (
            <div
              key={`ghost-${ghost.seq}`}
              className="artwork__frame artwork__frame--leaving"
              aria-hidden="true"
              onAnimationEnd={() => setGhost(null)}
            >
              <div className="artwork__cover">
                <img className="artwork__img" src={ghost.url} alt="" />
              </div>
            </div>
          )}
          <div key={coverKey ?? 'empty'} className="artwork__frame">
            <div className="artwork__cover">
              {artwork ? (
                <img
                  key={artwork}
                  className="artwork__img"
                  src={artwork}
                  width={600}
                  height={600}
                  alt={item ? `Cover of ${item.track.name}` : ''}
                  decoding="async"
                />
              ) : (
                <div className="artwork__placeholder" aria-hidden="true">
                  <CaracalMark size={56} />
                </div>
              )}
            </div>
            <svg
              className={safeDuration > 0 ? 'ring is-on' : 'ring'}
              viewBox="0 0 100 100"
              aria-hidden="true"
              focusable="false"
            >
              <path className="ring__track" d={RING_PATH} pathLength={100} vectorEffect="non-scaling-stroke" />
              <path
                className="ring__fill"
                d={RING_PATH}
                pathLength={100}
                vectorEffect="non-scaling-stroke"
                style={{ strokeDashoffset: 100 - progressPct }}
              />
            </svg>
          </div>
          {sourcePill && <span className="stage__pill">{sourcePill}</span>}
          {blockedOverlay}
          {messageOverlay}
        </div>
      )}

      <div className="sources">
        {options.length > 1 ? (
          <div className="segmented" role="radiogroup" aria-label="Sound source" style={segmentedStyle}>
            <span className="segmented__thumb" aria-hidden="true" />
            {options.map((option) => (
              <button
                key={option.mode}
                type="button"
                role="radio"
                aria-checked={mode === option.mode}
                className={mode === option.mode ? 'segmented__btn is-on' : 'segmented__btn'}
                title={option.title}
                onClick={() => onModeChange(option.mode)}
              >
                {option.label}
              </button>
            ))}
          </div>
        ) : (
          <span className="sources__note">30-second previews</span>
        )}
        <div className="sources__links">
          {appleUrl && playerKind !== 'apple' && (
            <a className="btn btn--sm btn--ghost" href={appleUrl} target="_blank" rel="noopener noreferrer">
              <MusicNoteIcon />
              Full song on Apple Music
              <ExternalLinkIcon />
            </a>
          )}
          {appleConfigured && !sources.apple && (
            <button
              type="button"
              className="btn btn--sm"
              onClick={onConnectApple}
              disabled={appleStatus === 'connecting'}
              title="Play full songs with your own Apple Music subscription"
            >
              <MusicNoteIcon />
              {appleStatus === 'connecting' ? 'Connecting…' : 'Connect Apple Music'}
            </button>
          )}
        </div>
      </div>

      <div className={item ? 'track' : 'track track--empty'}>
        <div className="track__dj">
          <CaracalMascot mood={mood} tempo={tempo} size={120} className="track__mascot" title="Caracal, your DJ" />
        </div>
        {item ? (
          <div key={item.track.id} className="track__body">
            <div className="track__head">
              <h2 className="track__name">
                <span className="track__title">{item.track.name}</span>
                {item.track.explicit && (
                  <span className="track__explicit" title="Explicit">
                    E
                  </span>
                )}
                <Equaliser tempo={tempo} energy={energy} live={playing} />
              </h2>
              <p className="track__meta">
                <span>{item.track.artists.join(', ')}</span>
                {item.track.year > 0 && (
                  <>
                    <span className="track__dot" aria-hidden="true">
                      ·
                    </span>
                    <span>{item.track.year}</span>
                  </>
                )}
              </p>
            </div>
            {item.track.genres.length > 0 && (
              <ul className="track__genres" aria-label="Genres">
                {item.track.genres.slice(0, MAX_GENRE_CHIPS).map((genre) => (
                  <li key={genre} className="pill">
                    {genre}
                  </li>
                ))}
              </ul>
            )}
            {item.reason && <p className="track__reason">{item.reason}</p>}
          </div>
        ) : (
          <div className="track__body">
            <h2 className="track__name">{queueLoaded && !queueLoading ? 'The floor is empty' : 'Loading…'}</h2>
            <p className="track__reason">
              {queueLoaded && !queueLoading
                ? 'Ask the DJ for something, or fetch a fresh batch of picks.'
                : 'Pulling a queue from your taste.'}
            </p>
          </div>
        )}
      </div>

      <div className="progress-row">
        <span className="time">{formatTime(clampedTime)}</span>
        <input
          type="range"
          className="range progress"
          min={0}
          max={safeDuration > 0 ? safeDuration : 1}
          step={0.5}
          value={safeDuration > 0 ? clampedTime : 0}
          onChange={(e) => onSeek(Number(e.target.value))}
          disabled={safeDuration === 0}
          aria-label="Seek"
          style={progressStyle}
        />
        <span className="time">{formatTime(safeDuration)}</span>
      </div>

      <div className="controls">
        <div className="controls__main">
          <button
            type="button"
            className="btn btn--icon btn--dislike"
            onClick={onDislike}
            disabled={!hasControls}
            aria-label="Dislike (D)"
            title="Dislike (D)"
          >
            <ThumbsDownIcon />
          </button>
          <button
            type="button"
            className="btn btn--icon btn--play"
            onClick={onTogglePlay}
            disabled={!media}
            aria-label={playing ? 'Pause (Space)' : 'Play (Space)'}
            title={playing ? 'Pause (Space)' : 'Play (Space)'}
          >
            {playing ? <PauseIcon size={24} /> : <PlayIcon size={24} />}
          </button>
          <button
            type="button"
            className="btn btn--icon"
            onClick={onNext}
            disabled={!hasControls}
            aria-label="Next (→)"
            title="Next (→)"
          >
            <NextIcon />
          </button>
          <span className="fx-anchor">
            <button
              type="button"
              className={liked ? 'btn btn--icon btn--like is-on' : 'btn btn--icon btn--like'}
              onClick={onLike}
              disabled={!hasControls}
              aria-pressed={liked}
              aria-label="Like (L)"
              title="Like (L)"
            >
              <HeartIcon filled={liked} />
            </button>
            {burst > 0 && <HeartBurst key={burst} />}
          </span>
        </div>

        <div className="volume">
          <button
            type="button"
            className="btn btn--icon btn--ghost"
            onClick={onToggleMute}
            aria-label={muted ? 'Unmute' : 'Mute'}
            title={muted ? 'Unmute' : 'Mute'}
          >
            {muted || volume === 0 ? <VolumeMutedIcon /> : <VolumeIcon />}
          </button>
          <input
            type="range"
            className="range volume__slider"
            min={0}
            max={100}
            step={1}
            value={muted ? 0 : volume}
            onChange={(e) => onVolume(Number(e.target.value))}
            aria-label="Volume"
            style={volumeStyle}
          />
        </div>
      </div>
    </section>
  )
}
