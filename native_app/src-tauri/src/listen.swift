// Texte écrit pendant qu'on dicte, par la reconnaissance vocale de macOS 26 et plus : tout se passe sur ce Mac, rien
// n'est envoyé ni enregistré. Compilé par build.rs, appelé par listen.rs, qui assemble les phrases et parle à la page.
//
// L'écoute double le micro de la page, qui garde son propre enregistrement : la machine maison le relit à la fin,
// plus juste sur les mots techniques. Ici, seulement ce qui s'affiche entre-temps.

import AVFoundation
import CoreAudio
import Speech

/// Évènement, numéro de la dictée, texte. Appelé depuis n'importe quel fil.
public typealias ListenCallback = @convention(c) (Int32, UnsafePointer<CChar>, UnsafePointer<CChar>) -> Void

// Mêmes numéros que dans listen.rs.
private enum Event: Int32 {
  case ready = 0, refused, partial, final, ended, failed
}

@_cdecl("nova_listen_available")
public func novaListenAvailable() -> Bool {
  guard #available(macOS 26, *) else { return false }
  Task { await Listening.shared.prepare() }
  return true
}

@_cdecl("nova_listen_start")
public func novaListenStart(_ id: UnsafePointer<CChar>, _ callback: @escaping ListenCallback) {
  let id = String(cString: id)
  guard #available(macOS 26, *) else { return tell(callback, .refused, id) }
  Task { await Listening.shared.start(id, callback) }
}

/// `keep` : les derniers mots sont encore donnés, puis « ended ». Sinon tout s'arrête sans un mot.
@_cdecl("nova_listen_stop")
public func novaListenStop(_ id: UnsafePointer<CChar>, _ keep: Bool) {
  let id = String(cString: id)
  guard #available(macOS 26, *) else { return }
  Task { await Listening.shared.stop(id, keep: keep) }
}

private func tell(_ callback: ListenCallback, _ event: Event, _ id: String, _ text: String = "") {
  id.withCString { id in text.withCString { text in callback(event.rawValue, id, text) } }
}

@available(macOS 26, *)
actor Listening {
  static let shared = Listening()
  /// La page arrête à 120 s ; au-delà, elle a disparu sans le dire.
  private static let maxSeconds = 125

  /// Dictée voulue : arrêtée pendant que le modèle se charge, elle n'ouvre pas le micro.
  private var wanted: String?
  private var current: Listener?
  private var downloading = false
  /// Langue et format du son, cherchés dès l'ouverture de l'appli : le micro s'ouvre alors sans attendre.
  private var known: (locale: Locale, format: AVAudioFormat)?

  func start(_ id: String, _ callback: @escaping ListenCallback) async {
    wanted = id
    await current?.cancel()
    current = nil
    // La page a déjà ouvert le micro : l'autorisation est là. Sinon, rien n'est demandé d'ici.
    guard AVCaptureDevice.authorizationStatus(for: .audio) == .authorized, let mic = Self.microphone(),
      let (locale, format) = await prepare(orDownload: true)
    else { return tell(callback, .refused, id) }
    let listener = Listener(id: id, transcriber: Self.transcriber(locale), format: format, callback: callback)
    guard wanted == id, await listener.begin(mic) else {
      await listener.cancel()
      return tell(callback, .refused, id)
    }
    guard wanted == id else { return await listener.cancel() }
    current = listener
    tell(callback, .ready, id)
    Task {
      try? await Task.sleep(for: .seconds(Self.maxSeconds))
      await self.stop(id, keep: true)
    }
  }

  func stop(_ id: String, keep: Bool) async {
    if wanted == id { wanted = nil }
    guard let listener = current, listener.id == id else { return }
    current = nil
    if keep { await listener.finish() } else { await listener.cancel() }
  }

  /// Français prêt sur ce Mac, null sinon. `orDownload` : le modèle est alors demandé à macOS, pour une prochaine dictée.
  @discardableResult
  func prepare(orDownload: Bool = false) async -> (locale: Locale, format: AVAudioFormat)? {
    if let known { return known }
    guard let locale = await DictationTranscriber.supportedLocale(equivalentTo: Locale(identifier: "fr-FR")) else {
      return nil
    }
    let transcriber = Self.transcriber(locale)
    // L'état est propre à chaque appli : la demande, sans suite si le modèle est déjà sur ce Mac, l'ouvre à celle-ci.
    if await AssetInventory.status(forModules: [transcriber]) != .installed {
      do {
        if let request = try await AssetInventory.assetInstallationRequest(supporting: [transcriber]) {
          if orDownload { download(request) }
          return nil
        }
      } catch {
        return nil
      }
    }
    guard let format = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [transcriber]) else { return nil }
    known = (locale, format)
    return known
  }

  /// Le mode « dictée » écrit presque mot à mot ; SpeechTranscriber attend la fin, ou une seconde entre deux textes.
  private static func transcriber(_ locale: Locale) -> DictationTranscriber {
    DictationTranscriber(
      locale: locale, contentHints: [], transcriptionOptions: [.punctuation], reportingOptions: [.volatileResults],
      attributeOptions: [])
  }

  /// La reconnaissance a échoué : le modèle a pu être retiré par macOS, il est cherché de nouveau la fois suivante.
  func doubt() { known = nil }

  private func download(_ request: AssetInstallationRequest) {
    guard !downloading else { return }
    downloading = true
    Task {
      try? await request.downloadAndInstall()
      self.downloading = false
    }
  }

  /// Micro par défaut, sauf celui d'écouteurs sans fil : l'ouvrir les passe en qualité « appel » (musique étouffée).
  /// Même règle que la page (mic.ts).
  private static func microphone() -> AVCaptureDevice? {
    let normal = AVCaptureDevice.default(for: .audio)
    let wireless = [kAudioDeviceTransportTypeBluetooth, kAudioDeviceTransportTypeBluetoothLE]
    guard let normal, wireless.contains(UInt32(bitPattern: normal.transportType)) else { return normal }
    let all = AVCaptureDevice.DiscoverySession(deviceTypes: [.microphone], mediaType: .audio, position: .unspecified)
    return all.devices.first { UInt32(bitPattern: $0.transportType) == kAudioDeviceTransportTypeBuiltIn } ?? normal
  }
}

/// Une dictée : le micro, donné au fur et à mesure à la reconnaissance.
@available(macOS 26, *)
final class Listener: NSObject, AVCaptureAudioDataOutputSampleBufferDelegate, @unchecked Sendable {
  let id: String
  private let callback: ListenCallback
  private let transcriber: DictationTranscriber
  private let analyzer: SpeechAnalyzer
  private let format: AVAudioFormat
  private let session = AVCaptureSession()
  private let queue = DispatchQueue(label: "nova.ecoute")
  private let input: AsyncStream<AnalyzerInput>
  private let feed: AsyncStream<AnalyzerInput>.Continuation
  private var results: Task<Void, Never>?
  /// Son du micro (48 kHz, plusieurs voies…) vers celui de la reconnaissance. Sur `queue` seulement.
  private var converter: AVAudioConverter?

  init(id: String, transcriber: DictationTranscriber, format: AVAudioFormat, callback: @escaping ListenCallback) {
    self.id = id
    self.transcriber = transcriber
    self.format = format
    self.callback = callback
    analyzer = SpeechAnalyzer(modules: [transcriber])
    (input, feed) = AsyncStream.makeStream(of: AnalyzerInput.self)
  }

  func begin(_ mic: AVCaptureDevice) async -> Bool {
    guard let source = try? AVCaptureDeviceInput(device: mic), session.canAddInput(source) else { return false }
    let output = AVCaptureAudioDataOutput()
    output.setSampleBufferDelegate(self, queue: queue)
    guard session.canAddOutput(output) else { return false }
    session.addInput(source)
    session.addOutput(output)
    // Le micro d'abord : ce qui est dit pendant que la reconnaissance démarre l'attend dans `input`.
    await withCheckedContinuation { done in
      queue.async {
        self.session.startRunning()
        done.resume()
      }
    }
    guard session.isRunning else { return false }
    return await listen()
  }

  /// Reconnaissance lancée ; ce qu'elle entend part à l'appli jusqu'à la fin du son.
  func listen() async -> Bool {
    results = Task { [transcriber, callback, id] in
      do {
        for try await result in transcriber.results {
          if Task.isCancelled { return }
          tell(callback, result.isFinal ? .final : .partial, id, String(result.text.characters))
        }
        if !Task.isCancelled { tell(callback, .ended, id) }
      } catch {
        if !Task.isCancelled { tell(callback, .failed, id) }
        await Listening.shared.doubt()
      }
      // Finie d'elle-même : le micro est rendu. (Après un arrêt demandé, il l'est déjà : sans effet.)
      if !Task.isCancelled { Task { await Listening.shared.stop(id, keep: false) } }
    }
    do {
      try await analyzer.start(inputSequence: input)
      return true
    } catch {
      return false
    }
  }

  func hear(_ buffer: AVAudioPCMBuffer) { feed.yield(AnalyzerInput(buffer: buffer)) }

  func finish() async {
    await silence()
    // Une fin ratée ferme aussi les résultats : la boucle ci-dessus dit « ended » ou « failed ».
    do { try await analyzer.finalizeAndFinishThroughEndOfInput() } catch { await analyzer.cancelAndFinishNow() }
  }

  func cancel() async {
    results?.cancel()
    await silence()
    await analyzer.cancelAndFinishNow()
  }

  /// Micro rendu, puis plus de son : dans cet ordre, rien n'arrive après la fin.
  private func silence() async {
    await withCheckedContinuation { done in
      queue.async {
        if self.session.isRunning { self.session.stopRunning() }
        self.feed.finish()
        done.resume()
      }
    }
  }

  func captureOutput(_: AVCaptureOutput, didOutput sample: CMSampleBuffer, from _: AVCaptureConnection) {
    let frames = AVAudioFrameCount(CMSampleBufferGetNumSamples(sample))
    guard frames > 0, let description = sample.formatDescription else { return }
    let given = AVAudioFormat(cmAudioFormatDescription: description)
    guard let raw = AVAudioPCMBuffer(pcmFormat: given, frameCapacity: frames) else { return }
    raw.frameLength = frames
    let status = CMSampleBufferCopyPCMDataIntoAudioBufferList(
      sample, at: 0, frameCount: Int32(frames), into: raw.mutableAudioBufferList)
    if status == noErr, let buffer = converted(raw) { hear(buffer) }
  }

  func converted(_ raw: AVAudioPCMBuffer) -> AVAudioPCMBuffer? {
    if raw.format == format { return raw }
    // Gardé d'un tampon à l'autre : sans cela, un clic à chaque raccord. Refait si le micro change de format.
    if converter?.inputFormat != raw.format { converter = AVAudioConverter(from: raw.format, to: format) }
    let room = Double(raw.frameLength) * format.sampleRate / raw.format.sampleRate + 64
    guard let converter, let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(room)) else {
      return nil
    }
    nonisolated(unsafe) var next: AVAudioPCMBuffer? = raw
    let status = converter.convert(to: buffer, error: nil) { _, state in
      state.pointee = next == nil ? .noDataNow : .haveData
      defer { next = nil }
      return next
    }
    return status == .error || buffer.frameLength == 0 ? nil : buffer
  }
}
