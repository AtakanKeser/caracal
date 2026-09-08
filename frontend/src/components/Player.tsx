import type { CSSProperties, RefObject } from 'react'
import { formatTime } from '../lib/format'
import type { QueueItem, Video } from '../types'
import type { PlayerState } from '../youtube'
import { HeartIcon, NextIcon, PauseIcon, PlayIcon, RefreshIcon, ThumbsDownIcon, VolumeIcon, VolumeMutedIcon } from './Icons'

interface PlayerProps {
  containerRef: RefObject<HTMLDivElement | null>
  item: QueueItem | null
  video: Video | null
  queueLoaded: boolean
  queueLoading: boolean
  playerError: string | null
  state: PlayerState
  /** Autoplay was blocked by the browser; show a big play affordance. */
  blocked: boolean
  currentTime: number
  duration: number
  volume: number
  muted: boolean
  liked: boolean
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

export function Player(props: PlayerProps) {
  const {
    containerRef,
    item,
    video,
    queueLoaded,
    queueLoading,
    playerError,
    state,
    blocked,
    currentTime,
    duration,
    volume,
    muted,
    liked,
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

  let overlay: string | null = null
  if (playerError) overlay = playerError
  else if (!queueLoaded || queueLoading) overlay = 'Warming up the turntable…'
  else if (!item) overlay = 'Nothing queued'
  else if (!video) overlay = 'Finding a video…'

  return (
    <section className="card player" aria-label="Now playing">
      <div className="video">
        <div className="video__frame" ref={containerRef} />
        {!overlay && blocked && (
          <div className="video__overlay video__overlay--blocked">
            <button type="button" className="btn btn--primary btn--big" onClick={onPlay} aria-label="Start playback">
              <PlayIcon size={28} />
              Tap to play
            </button>
            <span className="video__hint">Your browser paused autoplay until you press play once.</span>
          </div>
        )}
        {overlay && (
          <div className="video__overlay">
            <span>{overlay}</span>
            {queueLoaded && !queueLoading && !item && (
              <button type="button" className="btn btn--sm" onClick={onRefill}>
                <RefreshIcon />
                Get more picks
              </button>
            )}
          </div>
        )}
      </div>

      {item ? (
        <div className="track">
          <div className="track__head">
            <h2 className="track__name">
              {item.track.name}
              {item.track.explicit && (
                <span className="track__explicit" title="Explicit">
                  E
                </span>
              )}
            </h2>
            <p className="track__meta">
              <span>{item.track.artists.join(', ')}</span>
              <span className="track__dot" aria-hidden="true">
                ·
              </span>
              <span>{item.track.year}</span>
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
        <div className="track track--empty">
          <h2 className="track__name">{queueLoaded && !queueLoading ? 'The floor is empty' : 'Loading…'}</h2>
          <p className="track__reason">
            {queueLoaded && !queueLoading
              ? 'Ask the DJ for something, or fetch a fresh batch of picks.'
              : 'Pulling a queue from your taste.'}
          </p>
        </div>
      )}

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
            disabled={!video}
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
