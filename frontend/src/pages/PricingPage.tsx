import { ContentPage } from "../components/site/ContentPage";
import { PriceCalculator } from "../components/site/PriceCalculator";
import { useAppConfig } from "../context/AppConfigContext";
import { formatBrlFromCents, formatDurationSec } from "../utils/format";

export function PricingPage() {
  const { config } = useAppConfig();
  const pricePerMinute = formatBrlFromCents(Math.round(config.gpu_second_price_brl * 60 * 100));

  return (
    <ContentPage
      title="Preços"
      lead={`Você paga pelo tempo de GPU que a sua cena usa: ${pricePerMinute} por minuto, com pedido mínimo de ${formatBrlFromCents(config.min_price_centavos)}.`}
    >
      <PriceCalculator />

      <div className="prose section">
        <h2>Como a conta é feita</h2>
        <ol>
          <li>Medimos o tempo médio dos quadros da prévia, na sua própria cena.</li>
          <li>Multiplicamos pelos quadros que ainda faltam. Os da prévia não são cobrados.</li>
          <li>
            Somamos {formatDurationSec(config.fixed_overhead_sec)} de preparação e aplicamos o preço
            por segundo.
          </li>
        </ol>

        <h2>O valor não muda depois</h2>
        <p>
          O pedido tem um teto de tempo de {config.budget_cap_multiplier.toLocaleString("pt-BR")} vez
          o estimado. Se a cena passar disso, o render para, você recebe os quadros prontos e não há
          cobrança extra. Em pedidos pagos com créditos, a parte não renderizada volta para o saldo.
        </p>
      </div>
    </ContentPage>
  );
}
