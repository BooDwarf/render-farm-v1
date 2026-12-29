import { Loader2, Pause, Play } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "./ui/Button";

export interface PlayerFrame {
  number: number;
  url: string;
}

const FRAMES_PER_SECOND = 12;
const PARALLEL_DOWNLOADS = 6;

function loadImage(url: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error(url));
    image.src = url;
  });
}

/** Plays the finished frames in the browser, so nobody has to unzip them just to look. */
export function FramePlayer({ frames }: { frames: PlayerFrame[] }) {
  const [index, setIndex] = useState(0);
  const [isPlaying, setIsPlaying] = useState(false);
  const [loadedCount, setLoadedCount] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const isMounted = useRef(true);
  /** Holding the images keeps the browser from dropping them between two loops. */
  const loadedImages = useRef<HTMLImageElement[]>([]);

  useEffect(() => {
    isMounted.current = true;
    return () => {
      isMounted.current = false;
    };
  }, []);

  useEffect(() => {
    if (!isPlaying) return;
    const timer = window.setInterval(
      () => setIndex((current) => (current + 1) % frames.length),
      1000 / FRAMES_PER_SECOND,
    );
    return () => window.clearInterval(timer);
  }, [isPlaying, frames.length]);

  /** Frames are downloaded only when the person presses play: a sequence can be heavy. */
  const loadAll = useCallback(async () => {
    const queue = [...frames];
    loadedImages.current = [];
    setLoadedCount(0);
    const worker = async () => {
      for (let frame = queue.shift(); frame; frame = queue.shift()) {
        loadedImages.current.push(await loadImage(frame.url));
        if (isMounted.current) setLoadedCount((count) => (count ?? 0) + 1);
      }
    };
    await Promise.all(Array.from({ length: PARALLEL_DOWNLOADS }, worker));
  }, [frames]);

  const isLoading = loadedCount !== null && loadedCount < frames.length;

  const handleToggle = async () => {
    if (isPlaying) {
      setIsPlaying(false);
      return;
    }
    setError(null);
    try {
      if (loadedCount !== frames.length) await loadAll();
      if (isMounted.current) setIsPlaying(true);
    } catch {
      if (!isMounted.current) return;
      setLoadedCount(null);
      setError("Não foi possível carregar os quadros. Tente de novo.");
    }
  };

  const current = frames[Math.min(index, frames.length - 1)];
  if (!current) return null;

  return (
    <section className="player" aria-label="Resultado">
      <img
        className="player__image"
        src={current.url}
        alt={`Quadro ${current.number} finalizado`}
      />
      {frames.length > 1 && (
        <div className="player__controls">
          <Button
            type="button"
            variant="secondary"
            disabled={isLoading}
            onClick={() => void handleToggle()}
          >
            {isLoading ? (
              <Loader2 size={15} strokeWidth={1.6} className="animate-spin" aria-hidden="true" />
            ) : isPlaying ? (
              <Pause size={15} strokeWidth={1.6} aria-hidden="true" />
            ) : (
              <Play size={15} strokeWidth={1.6} aria-hidden="true" />
            )}
            {isLoading
              ? `Carregando ${loadedCount} de ${frames.length}`
              : isPlaying
                ? "Pausar"
                : "Reproduzir"}
          </Button>
          <input
            type="range"
            min={0}
            max={frames.length - 1}
            value={index}
            aria-label="Quadro"
            aria-valuetext={`Quadro ${current.number}`}
            onChange={(event) => {
              setIsPlaying(false);
              setIndex(Number(event.target.value));
            }}
          />
          <span className="caption player__count">
            Quadro {current.number} de {frames[frames.length - 1].number}
          </span>
        </div>
      )}
      {error && <p className="caption">{error}</p>}
    </section>
  );
}
