// Deleting a word can be taken back for a few seconds. Moving to another screen or closing the tab
// finishes the job at once, so nothing that was deleted turns up again.

import { api } from "./api.js";
import { toast } from "./ui.js";

const UNDO_MS = 8000;
const waiting = new Map(); // word id -> { timer, work }

export function deleteWithUndo(handId, word, onUndo) {
  const work = async () => {
    clearTimeout(waiting.get(word.id)?.timer);
    waiting.delete(word.id);
    takeDown(); // its Undo would no longer do anything
    try {
      await api.deleteWord(handId, word.id);
    } catch (error) {
      if (error.code === "not_found") return;
      onUndo();
      toast(`\u201c${word.text}\u201d wasn\u2019t deleted. ${error.message}`, { stay: true });
    }
  };
  waiting.set(word.id, { timer: setTimeout(work, UNDO_MS), work });
  const takeDown = toast(`Deleted \u201c${word.text}\u201d.`, {
    action: {
      label: "Undo",
      run: () => {
        clearTimeout(waiting.get(word.id)?.timer);
        if (waiting.delete(word.id)) onUndo();
      },
    },
  });
}

export const finishDeletes = () => Promise.all([...waiting.values()].map(({ work }) => work()));

addEventListener("pagehide", finishDeletes);
