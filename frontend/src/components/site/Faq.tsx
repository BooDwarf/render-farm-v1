import { ChevronDown } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import type { AppConfig } from "../../api/types";
import { canSignIn, useAppConfig } from "../../context/AppConfigContext";
import { formatBytes, formatHoursPt } from "../../utils/format";

interface FaqEntry {
  question: string;
  answer: ReactNode;
}

const DEMO_ENTRIES: FaqEntry[] = [
  {
    question: "Preciso pagar alguma coisa neste site?",
    answer:
      "Não. Esta é uma demonstração: o Pix é simulado e nenhum banco é acionado. Você aprova o pagamento com um botão e o pedido segue como se tivesse sido pago.",
  },
  {
    question: "As imagens das cenas prontas são renders de verdade?",
    answer: (
      <>
        Sim. Cada quadro foi renderizado antes com o Blender e o Cycles, e os tempos exibidos são os
        que o Blender levou. O servidor da demonstração não tem GPU, então ele entrega esses quadros
        em ritmo acelerado. Os detalhes estão em <Link to="/sobre">Sobre o projeto</Link>.
      </>
    ),
  },
  {
    question: "Por que não consigo enviar meu próprio arquivo?",
    answer:
      "Renderizar arquivos enviados exige uma GPU paga por segundo. O código do envio está pronto e pode ser ligado na configuração do servidor, mas fica desligado na demonstração.",
  },
];

function serviceEntries(config: AppConfig): FaqEntry[] {
  return [
    {
      question: "Quais arquivos são aceitos?",
      answer: `Arquivos .blend de até ${formatBytes(config.max_upload_size_bytes)}, salvos no Blender 4.2 ou mais novo, configurados para Cycles e com no máximo ${config.max_frames} quadros. As texturas precisam estar empacotadas no arquivo.`,
    },
    {
      question: "Como o preço é calculado?",
      answer: (
        <>
          Medimos o tempo dos quadros da prévia e multiplicamos pelos quadros que faltam. O cálculo
          completo e um simulador estão em <Link to="/precos">Preços</Link>.
        </>
      ),
    },
    {
      question: "E se a cena demorar mais que o estimado?",
      answer:
        "Você não paga a diferença. Existe um teto de tempo por pedido e, se ele for atingido, os quadros prontos ficam disponíveis para baixar. Em pedidos pagos com créditos, a parte não renderizada volta para o saldo.",
    },
    {
      question: "E se o render falhar?",
      answer:
        "O valor é devolvido automaticamente: pagamentos em Pix são estornados e pagamentos com créditos voltam para o saldo.",
    },
    {
      question: "Por quanto tempo meus arquivos ficam guardados?",
      answer: `Até ${formatHoursPt(config.retention_hours)}. Depois disso o .blend e os quadros são apagados automaticamente.`,
    },
    {
      question: "Preciso criar uma conta?",
      answer: canSignIn(config)
        ? "Não. Cada pedido tem um link próprio. A conta serve para guardar o histórico e pagar com créditos."
        : "Não. Cada pedido tem um link próprio. Guarde o seu, porque o site não envia e-mails.",
    },
  ];
}

export function Faq({ limit }: { limit?: number }) {
  const { config } = useAppConfig();
  const entries = [...(config.demo ? DEMO_ENTRIES : []), ...serviceEntries(config)];

  return (
    <div className="faq-list">
      {entries.slice(0, limit).map((entry) => (
        <details key={entry.question} className="faq-item">
          <summary>
            <span>{entry.question}</span>
            <ChevronDown size={16} strokeWidth={1.5} aria-hidden="true" />
          </summary>
          <p>{entry.answer}</p>
        </details>
      ))}
    </div>
  );
}
