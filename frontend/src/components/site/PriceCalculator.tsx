import { useState } from "react";
import { useAppConfig } from "../../context/AppConfigContext";
import { formatBrlFromCents, formatDurationSec } from "../../utils/format";
import { estimatePrice } from "../../utils/pricing";
import { Input } from "../ui/Input";
import { KeyValueList } from "../ui/KeyValueList";
import { Panel } from "../ui/Panel";

const MAX_SECONDS_PER_FRAME = 3600;

function parsePositive(raw: string, max: number): number | null {
  const value = Number(raw.trim().replace(",", "."));
  return raw.trim() && Number.isFinite(value) && value > 0 && value <= max ? value : null;
}

export function PriceCalculator() {
  const { config } = useAppConfig();
  const [framesInput, setFramesInput] = useState("250");
  const [secondsInput, setSecondsInput] = useState("20");

  const parsedFrames = parsePositive(framesInput, config.max_frames);
  const frames = parsedFrames !== null && Number.isInteger(parsedFrames) ? parsedFrames : null;
  const seconds = parsePositive(secondsInput, MAX_SECONDS_PER_FRAME);
  const estimate =
    frames !== null && seconds !== null ? estimatePrice(frames, seconds, config) : null;

  return (
    <div className="layout">
      <div className="layout__main">
        <Panel>
          <div>
            <h2 className="h2">Simule o valor</h2>
            <p className="caption">
              Use o tempo por quadro em uma GPU. Na dúvida, o pedido mede isso para você antes de
              cobrar.
            </p>
          </div>
          <div className="field-pair">
            <Input
              id="calc-frames"
              label="Quadros da animação"
              inputMode="numeric"
              value={framesInput}
              onChange={(event) => setFramesInput(event.target.value)}
              error={frames === null ? `Informe um número de 1 a ${config.max_frames}.` : null}
            />
            <Input
              id="calc-seconds"
              label="Segundos por quadro"
              inputMode="decimal"
              value={secondsInput}
              onChange={(event) => setSecondsInput(event.target.value)}
              error={
                seconds === null ? `Informe um tempo de até ${MAX_SECONDS_PER_FRAME} segundos.` : null
              }
            />
          </div>
        </Panel>
      </div>

      <aside className="aside">
        <section className="quote" aria-label="Valor simulado" aria-live="polite">
          <p className="label">Valor simulado</p>
          <p className="price">{estimate ? formatBrlFromCents(estimate.priceCents) : "—"}</p>
          <p className="quote__note">
            {estimate?.isMinimumPrice
              ? "Este tamanho de pedido cai no valor mínimo."
              : "O valor final sai da medição feita na sua cena."}
          </p>
          {estimate && (
            <KeyValueList
              items={[
                { label: "Quadros da prévia", value: String(estimate.sampleFrames) },
                { label: "Quadros a renderizar", value: String(estimate.remainingFrames) },
                { label: "Tempo de GPU", value: formatDurationSec(estimate.gpuSeconds) },
                { label: "Teto de tempo", value: formatDurationSec(estimate.maxSeconds) },
              ]}
            />
          )}
        </section>
      </aside>
    </div>
  );
}
