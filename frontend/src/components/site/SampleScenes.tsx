import { Download } from "lucide-react";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, listSampleScenes, orderSampleScene, sampleBlendUrl } from "../../api/client";
import type { SampleScene } from "../../api/types";
import { formatSecondsPt } from "../../utils/format";
import { Button } from "../ui/Button";
import { Message } from "../ui/Message";

function describeScene(scene: SampleScene): string {
  const frames = scene.total_frames === 1 ? "1 imagem" : `${scene.total_frames} quadros`;
  return `${frames} · ${scene.resolution_x} × ${scene.resolution_y} · ${scene.samples} amostras`;
}

export function SampleScenes() {
  const navigate = useNavigate();
  const [scenes, setScenes] = useState<SampleScene[] | null>(null);
  const [orderingId, setOrderingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    listSampleScenes()
      .then((items) => !cancelled && setScenes(items))
      .catch(
        () => !cancelled && setError("Não foi possível carregar as cenas. Recarregue a página."),
      );
    return () => {
      cancelled = true;
    };
  }, []);

  const handleOrder = async (scene: SampleScene) => {
    setError(null);
    setOrderingId(scene.id);
    try {
      const order = await orderSampleScene(scene.id);
      navigate(`/jobs/${order.job_id}#token=${encodeURIComponent(order.access_token)}`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Não foi possível abrir esta cena agora.");
      setOrderingId(null);
    }
  };

  return (
    <div className="space-y-4">
      {error && <Message variant="danger">{error}</Message>}
      <ul className="scenes" aria-busy={scenes === null && !error}>
        {scenes?.map((scene) => (
          <li key={scene.id} className="scene">
            <img
              className="scene__image"
              src={`/samples/${scene.id}.jpg`}
              alt={`Quadro renderizado da cena ${scene.title}`}
              width={640}
              height={360}
              loading="lazy"
            />
            <div className="scene__body">
              <h3 className="h2">{scene.title}</h3>
              <p>{scene.description}</p>
              <p className="caption">{describeScene(scene)}</p>
              <p className="caption">
                {formatSecondsPt(scene.average_frame_seconds)}{" "}
                {scene.total_frames === 1 ? "de render em CPU" : "por quadro em CPU"}
              </p>
              <div className="scene__actions">
                <Button
                  type="button"
                  loading={orderingId === scene.id}
                  disabled={orderingId !== null}
                  aria-label={`Usar a cena ${scene.title}`}
                  onClick={() => void handleOrder(scene)}
                >
                  Usar esta cena
                </Button>
                <a
                  className="btn btn--ghost"
                  href={sampleBlendUrl(scene.id)}
                  download
                  aria-label={`Baixar ${scene.filename}`}
                >
                  <Download size={15} strokeWidth={1.6} aria-hidden="true" />
                  .blend
                </a>
              </div>
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}
