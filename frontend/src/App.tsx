import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import * as api from './api'
import { describeError } from './api'
import { Chat } from './components/Chat'
import { Header } from './components/Header'
import { History } from './components/History'
import { RefreshIcon } from './components/Icons'
import { OfflineBanner } from './components/OfflineBanner'
import { Onboarding } from './components/Onboarding'
import { Player } from './components/Player'
import { QueuePanel } from './components/QueuePanel'
import { Splash } from './components/Splash'
import { Toasts } from './components/Toasts'
import { useChat } from './hooks/useChat'
import { useKeyboardShortcuts } from './hooks/useKeyboardShortcuts'
import { useProfile } from './hooks/useProfile'
import { useQueue } from './hooks/useQueue'
import { useYouTubePlayer } from './hooks/useYouTubePlayer'
import { toast } from './lib/toast'
import type { CommandResponse, ControlAction, OnboardingRequest } from './types'
import { UNPLAYABLE_ERROR_CODES } from './youtube'

type HealthStatus = 'checking' | 'ok' | 'offline'

interface HealthResult {
  attempt: number
  ok: boolean
}

export default function App() {
  const [healthAttempt, setHealthAttempt] = useState(0)
  const [healthResult, setHealthResult] = useState<HealthResult | null>(null)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [savingOnboarding, setSavingOnboarding] = useState(false)
  const [clearing, setClearing] = useState(false)
  const chatInputRef = useRef<HTMLInputElement | null>(null)

  // Startup health check; the banner offers a retry.
  useEffect(() => {
    let cancelled = false
    api
      .getHealth()
      .then(() => {
        if (!cancelled) setHealthResult({ attempt: healthAttempt, ok: true })
      })
      .catch(() => {
        if (!cancelled) setHealthResult({ attempt: healthAttempt, ok: false })
      })
    return () => {
      cancelled = true
    }
  }, [healthAttempt])

  const retryHealth = useCallback(() => setHealthAttempt((n) => n + 1), [])

  let health: HealthStatus = 'checking'
  if (healthResult && healthResult.attempt === healthAttempt) health = healthResult.ok ? 'ok' : 'offline'
  // Keep the banner up while a retry is in flight after a failure.
  const showOfflineBanner = healthResult !== null && !healthResult.ok

  const {
    profile,
    status: profileStatus,
    error: profileError,
    refresh,
    saveOnboarding,
    setProfile,
    retry: retryProfile,
  } = useProfile(health === 'ok')

  const activeProfile = profile && profile.onboarding ? profile : null
  const activeProfileId = activeProfile?.id ?? null

  const queue = useQueue(activeProfileId)
  const { onEnded, reportUnplayable, onPlaybackStarted, replaceQueue, next, jumpTo, like, dislike, reload } = queue
  const { current: nowPlaying, video: currentVideo, loaded: queueLoaded, loading: queueLoading } = queue

  const handlePlayerError = useCallback(
    (code: number) => {
      if (UNPLAYABLE_ERROR_CODES.has(code)) void reportUnplayable()
      else toast.error(`YouTube player error (${code})`)
    },
    [reportUnplayable],
  )

  // Progress of the current track, readable from callbacks without re-creating them.
  const progressRef = useRef<number | undefined>(undefined)

  const handleStalled = useCallback(() => {
    toast.info('Playback got stuck, moving on')
    next(progressRef.current)
  }, [next])

  const player = useYouTubePlayer({
    enabled: activeProfile !== null,
    onEnded,
    onError: handlePlayerError,
    onStalled: handleStalled,
  })
  const { loadVideo, stop, pause, play, adjustVolume, mute, unmute, toggle } = player
  const { currentTime: playerTime, duration: playerDuration } = player
  useEffect(() => {
    progressRef.current = playerDuration > 0 ? playerTime / playerDuration : undefined
  }, [playerTime, playerDuration])

  const skip = useCallback(() => next(progressRef.current), [next])
  const jumpToItem = useCallback((index: number) => jumpTo(index, progressRef.current), [jumpTo])

  // Hand each resolved video to the player.
  useEffect(() => {
    if (currentVideo) loadVideo(currentVideo.video_id)
  }, [currentVideo, loadVideo])

  // Nothing left to play → stop the embed.
  useEffect(() => {
    if (queueLoaded && !queueLoading && !nowPlaying) stop()
  }, [queueLoaded, queueLoading, nowPlaying, stop])

  // Log a play once the embed actually starts.
  useEffect(() => {
    if (player.state === 'playing') onPlaybackStarted()
  }, [player.state, onPlaybackStarted])

  // Lock screen / media keys: title, artist, artwork and the basic transport controls.
  useEffect(() => {
    if (!('mediaSession' in navigator)) return
    const session = navigator.mediaSession
    if (nowPlaying) {
      const artwork = currentVideo
        ? [{ src: `https://i.ytimg.com/vi/${currentVideo.video_id}/hqdefault.jpg`, sizes: '480x360', type: 'image/jpeg' }]
        : []
      session.metadata = new MediaMetadata({
        title: nowPlaying.track.name,
        artist: nowPlaying.track.artists.join(', '),
        album: 'Fennec AI DJ',
        artwork,
      })
    } else {
      session.metadata = null
    }
    session.playbackState = player.state === 'playing' ? 'playing' : player.state === 'paused' ? 'paused' : 'none'
    const bind = (action: MediaSessionAction, handler: MediaSessionActionHandler | null) => {
      try {
        session.setActionHandler(action, handler)
      } catch {
        // Action not supported by this browser.
      }
    }
    bind('play', () => play())
    bind('pause', () => pause())
    bind('nexttrack', () => skip())
    return () => {
      bind('play', null)
      bind('pause', null)
      bind('nexttrack', null)
    }
  }, [nowPlaying, currentVideo, player.state, play, pause, skip])

  const runControl = useCallback(
    (action: ControlAction | null) => {
      switch (action) {
        case 'pause':
          pause()
          break
        case 'resume':
          play()
          break
        case 'skip':
          skip()
          break
        case 'volume_up':
          adjustVolume(10)
          break
        case 'volume_down':
          adjustVolume(-10)
          break
        case 'mute':
          mute()
          break
        case 'unmute':
          unmute()
          break
        case 'like':
          like()
          break
        case 'dislike':
          dislike()
          break
        default:
          break
      }
    },
    [pause, play, skip, adjustVolume, mute, unmute, like, dislike],
  )

  const handleCommand = useCallback(
    (response: CommandResponse) => {
      const { intent, queue: newQueue } = response
      switch (intent.kind) {
        case 'control':
          runControl(intent.action)
          break
        case 'recommend':
        case 'play':
        case 'reset':
          if (newQueue) replaceQueue(newQueue)
          void refresh()
          break
        default:
          break
      }
    },
    [runControl, replaceQueue, refresh],
  )

  const chat = useChat(activeProfileId, handleCommand)

  const clearSteering = useCallback(async () => {
    if (!activeProfileId) return
    setClearing(true)
    try {
      const updated = await api.clearFilters(activeProfileId)
      setProfile(updated)
      await reload()
    } catch (err) {
      toast.error(describeError(err))
    } finally {
      setClearing(false)
    }
  }, [activeProfileId, setProfile, reload])

  const handleOnboarding = useCallback(
    async (data: OnboardingRequest) => {
      setSavingOnboarding(true)
      try {
        await saveOnboarding({ ...data, locale: navigator.language })
      } catch (err) {
        toast.error(describeError(err))
      } finally {
        setSavingOnboarding(false)
      }
    },
    [saveOnboarding],
  )

  const openHistory = useCallback(() => {
    setHistoryOpen(true)
    void refresh()
  }, [refresh])
  const closeHistory = useCallback(() => setHistoryOpen(false), [])
  const focusChat = useCallback(() => chatInputRef.current?.focus(), [])

  useKeyboardShortcuts(
    { togglePlay: toggle, next: skip, like, dislike, focusChat },
    activeProfile !== null && !historyOpen,
  )

  const steeringLabel = queue.meta?.label || activeProfile?.active_label || null
  const canClearSteering =
    (activeProfile?.active_filters?.length ?? 0) > 0 || (queue.meta?.filters.length ?? 0) > 0

  let content: ReactNode
  if (activeProfile) {
    content = (
      <>
        <Header
          label={steeringLabel}
          canClear={canClearSteering}
          relaxed={queue.meta?.relaxed ?? false}
          clearing={clearing}
          onClear={() => void clearSteering()}
          onOpenHistory={openHistory}
        />
        <main className="layout">
          <div className="layout__main">
            <Player
              containerRef={player.containerRef}
              item={nowPlaying}
              video={currentVideo}
              queueLoaded={queueLoaded}
              queueLoading={queueLoading}
              playerError={player.loadError}
              state={player.state}
              blocked={player.blocked}
              currentTime={player.currentTime}
              duration={player.duration}
              volume={player.volume}
              muted={player.muted}
              liked={queue.likedCurrent}
              onTogglePlay={toggle}
              onPlay={play}
              onNext={skip}
              onLike={like}
              onDislike={dislike}
              onSeek={player.seekTo}
              onVolume={player.setVolume}
              onToggleMute={player.toggleMute}
              onRefill={() => void reload()}
            />
            <Chat
              messages={chat.messages}
              busy={chat.busy}
              inputRef={chatInputRef}
              onSend={(text) => void chat.send(text)}
            />
          </div>
          <QueuePanel
            items={queue.upcoming}
            loading={queueLoading}
            coldStart={queue.meta?.cold_start ?? false}
            onJump={jumpToItem}
          />
        </main>
        {historyOpen && <History profileId={activeProfile.id} stats={activeProfile.stats} onClose={closeHistory} />}
      </>
    )
  } else if (profile) {
    content = <Onboarding submitting={savingOnboarding} onSubmit={(data) => void handleOnboarding(data)} />
  } else if (profileStatus === 'error') {
    content = (
      <Splash
        title="Could not load your profile"
        text={profileError ?? undefined}
        action={
          <button type="button" className="btn" onClick={retryProfile}>
            <RefreshIcon />
            Try again
          </button>
        }
      />
    )
  } else if (health === 'offline') {
    content = <Splash title="Waiting for the backend" text="Start the API, then hit retry above." />
  } else {
    content = <Splash title="Fennec AI DJ" text="Tuning in…" />
  }

  return (
    <div className="app">
      {showOfflineBanner && <OfflineBanner checking={health === 'checking'} onRetry={retryHealth} />}
      {content}
      <Toasts />
    </div>
  )
}
