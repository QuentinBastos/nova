import { type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

// Conversation vocale (« Parler à Nova », bouton des écouteurs de l'appli Android) : le micro écoute, le message part
// quand on se tait, Nova répond à voix haute, puis se coupe (ou réécoute si elle a posé une question). Micro simulé par un bruit modulé ou du silence (aucune voix) ; la
// transcription, la réponse et la synthèse vocale sont simulées dans le navigateur (le Nova jetable n'a ni Whisper
// ni Kokoro ni IA).
const FIX = join(__dirname, "..", "fixtures");
const WAV = readFileSync(join(FIX, "court-0.3s.wav"));

export function micro(file: string) {
  return {
    permissions: ["microphone"],
    launchOptions: {
      args: [
        "--use-fake-ui-for-media-stream",
        "--use-fake-device-for-media-stream",
        `--use-file-for-fake-audio-capture=${join(FIX, file)}`,
        "--autoplay-policy=no-user-gesture-required",
      ],
    },
  };
}

// Réponses de Nova, l'une après l'autre : d'abord une question (la conversation réécoute), puis une réponse simple
// (le micro se coupe, comme Siri).
const REPLIES = [
  ["**Il pleut** à Lyon, ", "tu veux un rappel pour le parapluie ?"],
  ["C’est noté, ", "rappel à 8 heures."],
];

export async function simuler(page: Page) {
  const asked = {
    stt: 0,
    chat: [] as Record<string, unknown>[],
    tts: [] as string[],
  };
  await page.route("**/backend/api/voice/stt", (route) => {
    asked.stt += 1;
    return route.fulfill({ json: { text: "Quel temps fait-il à Lyon ?" } });
  });
  await page.route("**/backend/api/chat", (route) => {
    asked.chat.push(JSON.parse(route.request().postData() || "{}"));
    const parts = REPLIES[Math.min(asked.chat.length - 1, REPLIES.length - 1)];
    const events = [
      { type: "start", engine: "PC Fixe", model: "qwen4" },
      ...parts.map((text) => ({ type: "token", text })),
      { type: "done", engine: "PC Fixe", model: "qwen4" },
    ];
    return route.fulfill({
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
      body: events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join(""),
    });
  });
  await page.route("**/backend/api/voice/tts", (route) => {
    asked.tts.push(JSON.parse(route.request().postData() || "{}").text);
    return route.fulfill({
      status: 200,
      headers: { "Content-Type": "audio/wav" },
      body: WAV,
    });
  });
  return asked;
}

export const bandeau = (page: Page) =>
  page.getByRole("status").filter({ hasText: "Conversation vocale" });
