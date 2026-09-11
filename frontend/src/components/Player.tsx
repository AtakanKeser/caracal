import { useEffect, useRef, useState, type CSSProperties, type RefObject } from 'react'
import type { AppleMusicStatus } from '../hooks/useAppleMusicPlayer'
import { appleMusicLink, formatTime, pluralize } from '../lib/format'
import type { Media, PlaybackMode, PlayerKind, PlayerState } from '../lib/playback'
import type { QueueItem } from '../types'
import { CaracalMark } from './CaracalMark'
import { Equaliser, TailSpinner } from './Decor'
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
import '../player.css'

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
  /** A request is being processed: show a quiet status beside the controls. */
  chatBusy: boolean
  /** Bumped for every dislike, including keyboard and chat, to acknowledge feedback. */
  dislikeTick: number
  /** Bumped when songs were put aside for next time and that is worth saying; `keptCount` is how many. */
  keptTick?: number
  keptCount?: number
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
  onRequest?: (message: string) => void
}

const SOURCE_OPTIONS: { mode: PlaybackMode; label: string }[] = [
  { mode: 'preview', label: 'Preview' },
  { mode: 'youtube', label: 'Full video' },
  { mode: 'apple', label: 'Apple Music' },
]

/** A printed record sleeve remains useful when a provider has no cover art. */
function RecordSleeve({ name }: { name: string }) {
  return (
    <div className="record-sleeve" aria-hidden="true">
      <div className="record-sleeve__imprint">
        <span>CARACAL RECORDS</span>
        <CaracalMark size={25} />
      </div>
      <div className="record-sleeve__disc">
        <i />
        <span>c.</span>
      </div>
      <div className="record-sleeve__caption">
        <span>{name}</span>
        <span>33⅓</span>
      </div>
    </div>
  )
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
    keptTick = 0,
    keptCount = 0,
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
    onRequest,
  } = props
  const playing = state === 'playing'
  const buffering = state === 'buffering'
  const safeDuration = Number.isFinite(duration) && duration > 0 ? duration : 0
  const clampedTime = Math.max(0, Math.min(Number.isFinite(currentTime) ? currentTime : 0, safeDuration))
  const progressStyle = {
    '--p': `${safeDuration ? (clampedTime / safeDuration) * 100 : 0}%`,
  } as CSSProperties
  const volumeStyle = { '--p': `${muted ? 0 : volume}%` } as CSSProperties
  const preview = media?.kind === 'preview' ? media.preview : null
  const artwork = preview?.artwork_url ?? null
  const [mobileControlsOpen, setMobileControlsOpen] = useState(false)
  const moreButtonRef = useRef<HTMLButtonElement>(null)
  const [failedArtwork, setFailedArtwork] = useState<string | null>(null)
  const appleUrl = preview?.apple_url ? appleMusicLink(preview.apple_url, affiliateToken) : null
  const videoMode = mode === 'youtube'
  const options = SOURCE_OPTIONS.filter(
    (option) => option.mode === 'preview' || (option.mode === 'youtube' ? sources.youtube : sources.apple),
  )
  const sourceRefs = useRef<(HTMLButtonElement | null)[]>([])
  const [feedback, setFeedback] = useState('')
  const [feedbackTick, setFeedbackTick] = useState(0)
  const seenFeedback = useRef({ liked, dislikeTick, keptTick })

  useEffect(() => {
    if (dislikeTick !== seenFeedback.current.dislikeTick) {
      setFeedback('Noted. Finding a better fit.')
      setFeedbackTick((tick) => tick + 1)
    } else if (keptTick !== seenFeedback.current.keptTick) {
      setFeedback(`Put ${pluralize(keptCount, 'song')} aside for next time.`)
      setFeedbackTick((tick) => tick + 1)
    } else if (liked && !seenFeedback.current.liked) {
      setFeedback('More like this. Got it.')
      setFeedbackTick((tick) => tick + 1)
    }
    seenFeedback.current = { liked, dislikeTick, keptTick }
  }, [liked, dislikeTick, keptTick, keptCount])
  useEffect(() => {
    if (!feedback) return
    const timeout = window.setTimeout(() => setFeedback(''), 2800)
    return () => window.clearTimeout(timeout)
  }, [feedback, feedbackTick])

  let overlay: string | null = null
  let overlayBusy = false
  if (videoMode && playerError) overlay = playerError
  else if (!queueLoaded || queueLoading) {
    overlay = 'Putting your records on…'
    overlayBusy = true
  } else if (!item) overlay = 'A fresh start sounds good.'
  else if (!media) {
    overlay = videoMode ? 'Finding the full video…' : 'Finding your preview…'
    overlayBusy = true
  }

  const status =
    queueLoading || !queueLoaded
      ? 'Tuning in'
      : buffering
        ? 'Buffering'
        : playing
          ? 'On the air'
          : item
            ? 'Ready when you are'
            : 'Between records'
  const track = item?.track
  return (
    <section
      className={`player${videoMode ? ' player--video' : ''}`}
      aria-label="Now playing"
      aria-busy={overlayBusy}
    >
      <div className="player__topline">
        <div className="player__status">
          <span className="player__channel">CARACAL RADIO</span>
          <span className={playing ? 'status-dot is-live' : 'status-dot'} />
          {status}
        </div>
        <div className="source-switch" role="radiogroup" aria-label="Sound source">
          {options.map((option, index) => (
            <button
              key={option.mode}
              ref={(node) => {
                sourceRefs.current[index] = node
              }}
              type="button"
              role="radio"
              aria-checked={mode === option.mode}
              tabIndex={mode === option.mode ? 0 : -1}
              className={mode === option.mode ? 'source-switch__option is-on' : 'source-switch__option'}
              onClick={() => onModeChange(option.mode)}
              onKeyDown={(event) => {
                if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key))
                  return
                event.preventDefault()
                event.stopPropagation()
                const next =
                  event.key === 'Home'
                    ? 0
                    : event.key === 'End'
                      ? options.length - 1
                      : (index +
                          (event.key === 'ArrowRight' || event.key === 'ArrowDown' ? 1 : -1) +
                          options.length) %
                        options.length
                const nextOption = options[next]
                if (nextOption) onModeChange(nextOption.mode)
                sourceRefs.current[next]?.focus()
              }}
            >
              {option.label}
            </button>
          ))}
        </div>
      </div>

      <div className="player__deck">
        <div className={videoMode ? 'stage video' : `stage artwork${playing ? ' is-playing' : ''}`}>
          {!videoMode && (
            <div className="vinyl-record" aria-hidden="true">
              <div className="vinyl-record__grooves" />
              <span className="vinyl-record__label">
                <CaracalMark size={29} />
                <span>SIDE A</span>
              </span>
            </div>
          )}
          {videoMode ? (
            <div className="video__frame" ref={containerRef} />
          ) : (
            <div className="artwork__frame" key={track?.id ?? 'empty'}>
              {artwork && failedArtwork !== artwork ? (
                <img
                  className="artwork__img"
                  src={artwork}
                  width={600}
                  height={600}
                  alt={`Cover artwork for ${track?.name ?? 'this record'}`}
                  decoding="async"
                  onError={() => setFailedArtwork(artwork)}
                />
              ) : (
                <RecordSleeve name={track?.name ?? 'Your next favorite'} />
              )}
            </div>
          )}
          {overlay && (
            <div className="stage__overlay" role="status">
              {overlayBusy && <TailSpinner size={26} />}
              <span>{overlay}</span>
              {queueLoaded && !queueLoading && !item && (
                <button className="btn btn--primary" type="button" onClick={onRefill}>
                  <RefreshIcon /> Find my next record
                </button>
              )}
            </div>
          )}
          {!overlay && blocked && (
            <div className="stage__overlay stage__overlay--blocked">
              <button type="button" className="stage__start" onClick={onPlay} aria-label="Start playback">
                <PlayIcon size={28} />
              </button>
              <span>Press play. Settle in.</span>
            </div>
          )}
          {!overlay && !blocked && autoMuted && (
            <button className="stage__unmute" type="button" onClick={onPlay}>
              <VolumeMutedIcon /> Tap to bring the sound in
            </button>
          )}
        </div>

        <div className="player__details">
          <div className="track" key={track?.id ?? 'empty'}>
            <div className="track__eyebrow">
              <span>NOW PLAYING</span>
              <Equaliser tempo={track?.features.tempo} energy={track?.features.energy} live={playing} />
            </div>
            <h2 className="track__name">
              {track?.name ?? (queueLoaded && !queueLoading ? 'Room for something new.' : 'One moment…')}
              {track?.explicit && (
                <span className="track__explicit" title="Explicit content" aria-label="Explicit content">
                  E
                </span>
              )}
            </h2>
            <p className="track__artist">{track?.primary_artist ?? 'Your next favorite is on its way.'}</p>
            {track && track.artists.length > 1 && (
              <details className="track__credits">
                <summary onKeyDown={(event) => event.stopPropagation()}>
                  With {track.artists.length - 1} more {track.artists.length === 2 ? 'artist' : 'artists'}
                </summary>
                <p>{track.artists.filter((artist) => artist !== track.primary_artist).join(', ')}</p>
              </details>
            )}
            {track && (
              <div className="track__edition">
                {track.year > 0 && <span>{track.year}</span>}
                {track.genres.slice(0, 2).map((genre) => (
                  <span key={genre}>{genre}</span>
                ))}
              </div>
            )}
            {item?.reason && <p className="track__reason">{item.reason}</p>}
          </div>

          {track && onRequest && (
            <div className="track__detours" aria-label="Explore this sound">
              <button
                type="button"
                disabled={chatBusy}
                onClick={() => onRequest(`Play more songs by ${track.primary_artist}`)}
              >
                More from this artist <ExternalLinkIcon size={12} />
              </button>
              {track.year >= 1900 && (
                <button
                  type="button"
                  disabled={chatBusy}
                  onClick={() =>
                    onRequest(
                      `Play more ${Math.floor(track.year / 10) * 10}s music like ${track.name} by ${track.primary_artist}`,
                    )
                  }
                >
                  Stay in the {Math.floor(track.year / 10) * 10}s <ExternalLinkIcon size={12} />
                </button>
              )}
            </div>
          )}
          <div className="track__catalogue">
            <span>{track?.families[0] ?? 'YOUR PERSONAL ROTATION'}</span>
            <span>
              {track && track.duration_ms > 0 ? formatTime(track.duration_ms / 1000) : '—'} / FULL TRACK
            </span>
          </div>
        </div>
      </div>

      <div className="player__bottomline">
        <div className="player__source-note">
          <span className="player__source-icon">
            <MusicNoteIcon size={14} />
          </span>
          <span>
            {playerKind === 'apple'
              ? 'Apple Music · full song'
              : videoMode
                ? 'YouTube · full video'
                : '30-second preview'}
          </span>
          {appleUrl && playerKind !== 'apple' && (
            <a
              href={appleUrl}
              target="_blank"
              rel="noopener noreferrer"
              aria-label="Open full song on Apple Music"
              title="Open full song on Apple Music"
            >
              <ExternalLinkIcon size={14} />
            </a>
          )}
        </div>
        <span className="player__feedback" role="status">
          <span key={feedbackTick}>
            {feedback || (chatBusy ? 'Finding your next direction…' : 'Your taste. Always evolving.')}
          </span>
        </span>
      </div>
      {appleConfigured && !sources.apple && (
        <div className="player__footnote">
          <button
            className="player__connect"
            type="button"
            onClick={onConnectApple}
            disabled={appleStatus === 'connecting'}
          >
            {appleStatus === 'connecting' ? 'Connecting…' : 'Connect Apple Music for full songs'}
            <ExternalLinkIcon size={12} />
          </button>
        </div>
      )}
      <div
        className="transport-dock"
        aria-label="Playback controls"
        onKeyDown={(event) => {
          if (event.key === 'Escape' && mobileControlsOpen) {
            event.stopPropagation()
            setMobileControlsOpen(false)
            moreButtonRef.current?.focus()
          }
        }}
        onBlur={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget)) setMobileControlsOpen(false)
        }}
      >
        <div className="transport-dock__record">
          <div className="transport-dock__art">
            {artwork && failedArtwork !== artwork ? <img src={artwork} alt="" /> : <CaracalMark size={24} />}
          </div>
          <div>
            <strong>{track?.name ?? 'Your next record'}</strong>
            <span>{track?.primary_artist ?? 'Caracal radio'}</span>
          </div>
        </div>
        <div className="player__transport">
          <div className="progress-row">
            <input
              type="range"
              className="range progress"
              min={0}
              max={safeDuration || 1}
              step={0.5}
              value={clampedTime}
              onChange={(event) => onSeek(Number(event.target.value))}
              disabled={!safeDuration}
              aria-label="Seek"
              aria-valuetext={`${formatTime(clampedTime)} of ${formatTime(safeDuration)}`}
              style={progressStyle}
            />
            <div className="progress-row__times">
              <span>{formatTime(clampedTime)}</span>
              <span>{formatTime(safeDuration)}</span>
            </div>
          </div>
          <div className="controls">
            <div className="controls__main">
              <button
                type="button"
                className="control control--play"
                onClick={onTogglePlay}
                disabled={!media}
                aria-label={playing || buffering ? 'Pause (Space)' : 'Play (Space)'}
                title={playing || buffering ? 'Pause (Space)' : 'Play (Space)'}
              >
                {buffering ? (
                  <TailSpinner size={25} />
                ) : playing ? (
                  <PauseIcon size={25} />
                ) : (
                  <PlayIcon size={25} />
                )}
              </button>
              <button
                type="button"
                className="control"
                onClick={onNext}
                disabled={!item}
                aria-label="Next (→)"
                title="Next (→)"
              >
                <NextIcon size={23} />
              </button>
            </div>
            <div className="controls__feedback">
              <button
                type="button"
                className="control control--dislike"
                onClick={onDislike}
                disabled={!item}
                aria-label="Dislike (D)"
                title="Less like this (D)"
              >
                <ThumbsDownIcon size={18} />
              </button>
              <button
                type="button"
                className={`control control--like${liked ? ' is-on' : ''}`}
                onClick={onLike}
                disabled={!item}
                aria-pressed={liked}
                aria-label="Like (L)"
                title={liked ? 'Added to your taste' : 'More like this (L)'}
              >
                <HeartIcon size={21} filled={liked} />
              </button>
              <button
                ref={moreButtonRef}
                type="button"
                className="control control--more"
                aria-label="More playback controls"
                aria-expanded={mobileControlsOpen}
                aria-controls="extra-playback-controls"
                onClick={() => setMobileControlsOpen(!mobileControlsOpen)}
              >
                <span aria-hidden="true">···</span>
              </button>
            </div>
          </div>
        </div>
        <div
          id="extra-playback-controls"
          className={`transport-dock__right${mobileControlsOpen ? ' is-open' : ''}`}
        >
          <span className="transport-dock__quality">
            {videoMode ? 'FULL VIDEO' : playerKind === 'apple' ? 'APPLE MUSIC' : '30 SEC PREVIEW'}
          </span>{' '}
          <div className="volume">
            <button
              type="button"
              className="volume__toggle"
              onClick={onToggleMute}
              aria-label={muted ? 'Unmute' : 'Mute'}
              title={muted ? 'Unmute' : 'Mute'}
            >
              {muted || volume === 0 ? <VolumeMutedIcon size={17} /> : <VolumeIcon size={17} />}
            </button>
            <input
              type="range"
              className="range volume__slider"
              min={0}
              max={100}
              step={1}
              value={muted ? 0 : volume}
              onChange={(event) => onVolume(Number(event.target.value))}
              aria-label="Volume"
              aria-valuetext={`${muted ? 0 : volume}%`}
              style={volumeStyle}
            />
          </div>
          <button
            type="button"
            className="transport-dock__less"
            onClick={() => {
              onDislike()
              setMobileControlsOpen(false)
              moreButtonRef.current?.focus()
            }}
            disabled={!item}
          >
            <ThumbsDownIcon size={16} /> Less like this
          </button>
        </div>
      </div>
    </section>
  )
}
