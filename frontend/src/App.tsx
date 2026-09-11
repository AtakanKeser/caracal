import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import * as api from './api'
import { describeError } from './api'
import { Chat, type PlanStatus } from './components/Chat'
import { Header } from './components/Header'
import { History } from './components/History'
import { RefreshIcon } from './components/Icons'
import { OfflineBanner } from './components/OfflineBanner'
import { Onboarding } from './components/Onboarding'
import { Player } from './components/Player'
import { QueuePanel } from './components/QueuePanel'
import { Splash } from './components/Splash'
import { Toasts } from './components/Toasts'
import { useAppleMusicPlayer } from './hooks/useAppleMusicPlayer'
import { useAuth } from './hooks/useAuth'
import { useAudioPlayer } from './hooks/useAudioPlayer'
import { useChat } from './hooks/useChat'
import { useKeyboardShortcuts } from './hooks/useKeyboardShortcuts'
import { useMusicConfig } from './hooks/useMusicConfig'
import { usePlaybackMode } from './hooks/usePlaybackMode'
import { useProfile } from './hooks/useProfile'
import { useQueue, type QueueControls } from './hooks/useQueue'
import { useVolume } from './hooks/useVolume'
import { useYouTubePlayer } from './hooks/useYouTubePlayer'
import { APP_NAME } from './lib/constants'
import { detectCountry } from './lib/locale'
import { mediaKindFor, playerFor, sourceFor, type Media, type PlaybackMode, type PlayerControls } from './lib/playback'
import { toast } from './lib/toast'
import { volumeStore } from './lib/volume'
import type { CommandResponse, ControlAction, OnboardingRequest, Profile } from './types'
import { UNPLAYABLE_ERROR_CODES } from './youtube'

/** iTunes storefront for previews, from the browser language. */
const COUNTRY = detectCountry()
/** Songs the embed refused in a row before the app stops trying and goes back to previews. */
const REFUSALS_BEFORE_PREVIEW = 3

type HealthStatus = 'checking' | 'ok' | 'offline'

interface HealthResult {
  attempt: number
  ok: boolean
}

/** The DJ-chat budget reported by the latest command, valid for the profile it was seen with. */
interface CommandBudget {
  profile: Profile
  remaining: number
}

export default function App() {
  const [healthAttempt, setHealthAttempt] = useState(0)
  const [healthResult, setHealthResult] = useState<HealthResult | null>(null)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [savingOnboarding, setSavingOnboarding] = useState(false)
  const [clearing, setClearing] = useState(false)
  const [commandBudget, setCommandBudget] = useState<CommandBudget | null>(null)
  // Counts dislikes from every entry point (button, D key, chat) so the player can shake once each.
  const [dislikeTick, setDislikeTick] = useState(0)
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
    resetTaste,
    startOver,
  } = useProfile(health === 'ok')

  // Sign in with Google: the account profile replaces whatever profile was in use.
  const auth = useAuth({ enabled: health === 'ok', currentProfileId: profile?.id ?? null, onAccount: setProfile })

  const activeProfile = profile && profile.onboarding ? profile : null
  const activeProfileId = activeProfile?.id ?? null

  const { config: musicConfig, loaded: musicConfigLoaded } = useMusicConfig(health === 'ok')

  // Progress of the current track, readable from callbacks without re-creating them.
  const progressRef = useRef<number | undefined>(undefined)

  // The players report to the queue and the queue picks the player: the hooks meet through a ref.
  const queueRef = useRef<QueueControls | null>(null)

  const handleEnded = useCallback(() => {
    queueRef.current?.onEnded()
  }, [])

  const handleStalled = useCallback(() => {
    toast.info('Playback got stuck, moving on')
    queueRef.current?.next(progressRef.current)
  }, [])

  /** The <audio> clip or MusicKit could not play the item. */
  const handleMediaError = useCallback((message: string) => {
    queueRef.current?.skipUnplayable(message)
  }, [])

  // Songs in a row the embed would not play. A browser that refuses every video would otherwise
  // send the queue skipping through the whole catalog in silence.
  const refusedRef = useRef({ track: '', songs: 0 })
  const setModeRef = useRef<(mode: PlaybackMode) => void>(() => {})

  /** The YouTube embed reported an error code. */
  const handleVideoError = useCallback((code: number) => {
    if (!UNPLAYABLE_ERROR_CODES.has(code)) {
      toast.error(`YouTube player error (${code})`)
      return
    }
    const trackId = queueRef.current?.current?.track.id ?? ''
    const refused = refusedRef.current
    if (refused.track !== trackId) {
      refused.track = trackId
      refused.songs += 1
    }
    if (refused.songs >= REFUSALS_BEFORE_PREVIEW) {
      refused.songs = 0
      toast.info('YouTube will not play videos in this browser — back to previews')
      setModeRef.current('preview')
      return
    }
    void queueRef.current?.reportUnplayable()
  }, [])

  const apple = useAppleMusicPlayer({ onEnded: handleEnded, onError: handleMediaError, onStalled: handleStalled })
  const appleConnected = apple.status === 'connected'

  const { requested: requestedMode, mode, setMode } = usePlaybackMode(musicConfig, musicConfigLoaded, appleConnected)

  // Which player carries the sound is decided per item (Apple Music needs the storefront id),
  // and feedback reports that player as its `source`.
  const modeRef = useRef(mode)
  const appleConnectedRef = useRef(appleConnected)
  useEffect(() => {
    modeRef.current = mode
    appleConnectedRef.current = appleConnected
    setModeRef.current = setMode
  })
  const sourceForMedia = useCallback(
    (media: Media | null) => sourceFor(playerFor(modeRef.current, appleConnectedRef.current, media)),
    [],
  )

  // The first queue waits for the sound-source answer, so a remembered mode starts in its own source.
  const queueProfileId = musicConfigLoaded ? activeProfileId : null
  const queue = useQueue(queueProfileId, { mediaKind: mediaKindFor(mode), country: COUNTRY, sourceFor: sourceForMedia })
  useEffect(() => {
    queueRef.current = queue
  })
  const { onPlaybackStarted, replaceQueue, next, jumpTo, like, dislike, reload } = queue
  const { current: nowPlaying, media, loaded: queueLoaded, loading: queueLoading } = queue

  const activePlayerKind = playerFor(mode, appleConnected, media)

  const audio = useAudioPlayer({
    enabled: activeProfile !== null,
    onEnded: handleEnded,
    onError: handleMediaError,
    onStalled: handleStalled,
  })
  const youtube = useYouTubePlayer({
    enabled: activeProfile !== null && mode === 'youtube',
    onEnded: handleEnded,
    onError: handleVideoError,
    onStalled: handleStalled,
  })

  let active: PlayerControls = audio
  if (activePlayerKind === 'youtube') active = youtube
  else if (activePlayerKind === 'apple') active = apple
  const { play: activePlay, pause: activePause, toggle: activeToggle } = active
  const { state: activeState, currentTime: activeTime, duration: activeDuration } = active
  const { volume, muted } = useVolume()

  useEffect(() => {
    progressRef.current = activeDuration > 0 ? activeTime / activeDuration : undefined
  }, [activeTime, activeDuration])

  const skip = useCallback(() => next(progressRef.current), [next])
  const jumpToItem = useCallback((index: number) => jumpTo(index, progressRef.current), [jumpTo])
  const dislikeWithShake = useCallback(() => {
    setDislikeTick((n) => n + 1)
    dislike()
  }, [dislike])

  // Hand the resolved media to the player for the current mode. Every other player goes quiet
  // at once — also while the next item resolves, and when nothing is queued — so a clip never
  // keeps playing (or reports "ended") after a skip or a mode switch. Switching modes mid-track
  // re-runs this and restarts the item in the new source.
  const { load: loadClip, stop: stopClip } = audio
  const { loadVideo, stop: stopVideo } = youtube
  const { load: loadSong, stop: stopSong } = apple
  useEffect(() => {
    if (activePlayerKind !== 'audio' || !media) stopClip()
    if (activePlayerKind !== 'youtube' || !media) stopVideo()
    if (activePlayerKind !== 'apple' || !media) stopSong()
    if (!media) return
    if (activePlayerKind === 'youtube') {
      if (media.kind === 'video') loadVideo(media.video.video_id)
    } else if (activePlayerKind === 'apple') {
      if (media.kind === 'preview' && media.preview.apple_track_id !== null) loadSong(media.preview.apple_track_id)
    } else if (media.kind === 'preview') {
      loadClip(media.preview.preview_url)
    }
  }, [media, activePlayerKind, loadClip, stopClip, loadVideo, stopVideo, loadSong, stopSong])

  // Log a play once the active player actually starts. A video that plays also clears the run of
  // refusals: whatever the embed disliked, it was not this browser.
  useEffect(() => {
    if (activeState !== 'playing') return
    refusedRef.current = { track: '', songs: 0 }
    onPlaybackStarted()
  }, [activeState, onPlaybackStarted])

  // A listener who chose Apple Music last time: reconnect quietly, fall back to previews if that fails.
  const { connect: connectApple, status: appleStatus } = apple
  useEffect(() => {
    if (!activeProfileId || !musicConfigLoaded || !musicConfig.apple_music) return
    if (requestedMode !== 'apple' || appleStatus !== 'idle') return
    void connectApple().then((ok) => {
      if (!ok) setMode('preview')
    })
  }, [activeProfileId, musicConfigLoaded, musicConfig.apple_music, requestedMode, appleStatus, connectApple, setMode])

  const handleConnectApple = useCallback(() => {
    void connectApple().then((ok) => {
      if (ok) setMode('apple')
    })
  }, [connectApple, setMode])

  // Lock screen / media keys: title, artist, artwork and the basic transport controls.
  const artworkUrl = media?.kind === 'preview' ? media.preview.artwork_url : null
  const videoId = media?.kind === 'video' ? media.video.video_id : null
  useEffect(() => {
    if (!('mediaSession' in navigator)) return
    const session = navigator.mediaSession
    if (nowPlaying) {
      const artwork: MediaImage[] = []
      if (artworkUrl) artwork.push({ src: artworkUrl, sizes: '600x600', type: 'image/jpeg' })
      else if (videoId) {
        artwork.push({ src: `https://i.ytimg.com/vi/${videoId}/hqdefault.jpg`, sizes: '480x360', type: 'image/jpeg' })
      }
      session.metadata = new MediaMetadata({
        title: nowPlaying.track.name,
        artist: nowPlaying.track.artists.join(', '),
        album: APP_NAME,
        artwork,
      })
    } else {
      session.metadata = null
    }
    session.playbackState = activeState === 'playing' ? 'playing' : activeState === 'paused' ? 'paused' : 'none'
    const bind = (action: MediaSessionAction, handler: MediaSessionActionHandler | null) => {
      try {
        session.setActionHandler(action, handler)
      } catch {
        // Action not supported by this browser.
      }
    }
    bind('play', () => activePlay())
    bind('pause', () => activePause())
    bind('nexttrack', () => skip())
    return () => {
      bind('play', null)
      bind('pause', null)
      bind('nexttrack', null)
    }
  }, [nowPlaying, artworkUrl, videoId, activeState, activePlay, activePause, skip])

  const runControl = useCallback(
    (action: ControlAction | null) => {
      switch (action) {
        case 'pause':
          activePause()
          break
        case 'resume':
          activePlay()
          break
        case 'skip':
          skip()
          break
        case 'volume_up':
          volumeStore.adjust(10)
          break
        case 'volume_down':
          volumeStore.adjust(-10)
          break
        case 'mute':
          volumeStore.mute()
          break
        case 'unmute':
          volumeStore.unmute()
          break
        case 'like':
          like()
          break
        case 'dislike':
          dislikeWithShake()
          break
        default:
          break
      }
    },
    [activePause, activePlay, skip, like, dislikeWithShake],
  )

  const handleCommand = useCallback(
    (response: CommandResponse) => {
      const { intent, queue: newQueue } = response
      if (activeProfile && typeof intent.llm_remaining_today === 'number') {
        setCommandBudget({ profile: activeProfile, remaining: intent.llm_remaining_today })
      }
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
    [activeProfile, runControl, replaceQueue, refresh],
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
    { togglePlay: activeToggle, next: skip, like, dislike: dislikeWithShake, focusChat },
    activeProfile !== null && !historyOpen,
  )

  const steeringLabel = queue.meta?.label || activeProfile?.active_label || null
  const canClearSteering =
    (activeProfile?.active_filters?.length ?? 0) > 0 || (queue.meta?.filters.length ?? 0) > 0

  // The plan line: the profile's plan, with the budget from the latest command while it is fresher.
  const plan = activeProfile?.plan ?? null
  let planStatus: PlanStatus | null = null
  if (activeProfile && plan) {
    const fromCommand = commandBudget && commandBudget.profile === activeProfile ? commandBudget.remaining : null
    planStatus = {
      name: plan.name,
      limit: plan.llm_limit_per_day,
      remaining: fromCommand ?? plan.llm_remaining_today,
    }
  }

  let content: ReactNode
  if (activeProfile) {
    content = (
      <>
        <Header
          label={steeringLabel}
          canClear={canClearSteering}
          relaxed={queue.meta?.relaxed ?? false}
          dropped={queue.meta?.dropped ?? []}
          clearing={clearing}
          onClear={() => void clearSteering()}
          onOpenHistory={openHistory}
          onResetTaste={() => void resetTaste().then(() => void queue.reload())}
          onStartOver={startOver}
          googleClientId={auth.googleClientId}
          account={activeProfile}
          authBusy={auth.busy}
          onCredential={(credential) => void auth.signIn(credential)}
          onSignOut={auth.signOut}
        />
        <main className="room" id="main-content" tabIndex={-1}>
          <div className="room__intro">
            <div>
              <p className="room__eyebrow">HANDPICKED BY YOUR TASTE</p>
              <h1 className="room__title">Stay for the <em>next song.</em></h1>
            </div>
            <p className="room__description">A station that gets to know you.<br />Make a request. See where it takes you.</p>
          </div>
          <div className="layout">
          <div className="layout__main">
            <Player
              containerRef={youtube.containerRef}
              item={nowPlaying}
              media={media}
              mode={mode}
              playerKind={activePlayerKind}
              sources={{ youtube: musicConfigLoaded && musicConfig.youtube, apple: appleConnected }}
              appleConfigured={musicConfigLoaded && musicConfig.apple_music}
              appleStatus={apple.status}
              affiliateToken={musicConfig.affiliate_token}
              queueLoaded={queueLoaded}
              queueLoading={queueLoading}
              playerError={youtube.loadError}
              state={activeState}
              blocked={active.blocked}
              autoMuted={activePlayerKind === 'youtube' && youtube.autoMuted}
              currentTime={activeTime}
              duration={activeDuration}
              volume={volume}
              muted={muted}
              liked={queue.likedCurrent}
              chatBusy={chat.busy}
              dislikeTick={dislikeTick}
              onModeChange={setMode}
              onConnectApple={handleConnectApple}
              onTogglePlay={activeToggle}
              onPlay={activePlay}
              onNext={skip}
              onLike={like}
              onDislike={dislikeWithShake}
              onSeek={active.seekTo}
              onVolume={volumeStore.set}
              onToggleMute={volumeStore.toggleMute}
              onRefill={() => void reload()}
            />
            <Chat
              messages={chat.messages}
              busy={chat.busy}
              inputRef={chatInputRef}
              plan={planStatus}
              onSend={(text) => void chat.send(text)}
            />
          </div>
          <QueuePanel
            items={queue.upcoming}
            loading={queueLoading}
            coldStart={queue.meta?.cold_start ?? false}
            onJump={jumpToItem}
          />
          </div>
        </main>
        <footer className="room__footer"><span>CARACAL — GOOD LISTENING.</span><span>Made for your ears. Shaped by your taste.</span></footer>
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
    content = <Splash title="A brief intermission." text="We’re having trouble connecting. Try again in a moment." />
  } else {
    content = <Splash title={APP_NAME} text="Tuning in…" busy />
  }

  return (
    <div className="app">
      {activeProfile && <a className="skip-link" href="#main-content">Skip to listening room</a>}
      {showOfflineBanner && <OfflineBanner checking={health === 'checking'} onRetry={retryHealth} />}
      {content}
      <Toasts />
    </div>
  )
}
