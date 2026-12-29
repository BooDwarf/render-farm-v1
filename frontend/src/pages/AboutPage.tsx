import { ContentPage } from "../components/site/ContentPage";
import { useAppConfig } from "../context/AppConfigContext";

const PARTS = [
  {
    name: "Site",
    stack: "React, TypeScript, Vite",
    role: "As telas que você está usando. Consulta a API para acompanhar cada pedido.",
  },
  {
    name: "API",
    stack: "Python, FastAPI, SQLAlchemy",
    role: "Guarda os pedidos, calcula preços, confere pagamentos e controla cada etapa.",
  },
  {
    name: "Banco de dados",
    stack: "PostgreSQL ou SQLite",
    role: "Pedidos, pagamentos e o extrato de créditos, que só recebe linhas novas.",
  },
  {
    name: "Worker",
    stack: "Python, Blender, Cycles",
    role: "Renderiza em outra máquina, sem acesso ao banco nem às chaves de pagamento.",
  },
  {
    name: "Add-on",
    stack: "Python dentro do Blender",
    role: "Envia a cena aberta direto do Blender para a API.",
  },
];

export function AboutPage() {
  const { config } = useAppConfig();

  return (
    <ContentPage
      title="Sobre o projeto"
      lead="Uma render farm para artistas brasileiros: preço em reais, Pix e valor fechado antes de pagar."
    >
      {config.demo && (
        <div className="prose">
          <h2>O que é real nesta demonstração</h2>
          <p>
            O site, a API, o cálculo de preço, o extrato de créditos e o worker são os mesmos do
            serviço completo. Três coisas mudam:
          </p>
          <ul>
            <li>
              <strong>Os quadros já estavam prontos.</strong> Eles foram renderizados antes, com o
              Blender e o Cycles em CPU, porque o servidor gratuito não tem GPU. O worker os entrega
              em ritmo acelerado. Os tempos exibidos são os que o Blender levou.
            </li>
            <li>
              <strong>O Pix é simulado.</strong> Fora da demonstração, a cobrança passa pelo Mercado
              Pago.
            </li>
            <li>
              <strong>Nenhum e-mail é enviado.</strong> As contas demo são temporárias e não pedem
              seus dados.
            </li>
          </ul>
        </div>
      )}

      <section className="section">
        <h2 className="section__title">As partes do sistema</h2>
        <dl className="parts">
          {PARTS.map((part) => (
            <div key={part.name}>
              <dt>
                {part.name}
                <span className="caption">{part.stack}</span>
              </dt>
              <dd>{part.role}</dd>
            </div>
          ))}
        </dl>
      </section>

      <div className="prose section">
        <h2>Decisões que mais pesaram</h2>
        <p>
          <strong>Quem paga recebe os quadros ou o dinheiro de volta.</strong> Uma rotina revisa os
          pedidos pagos a cada poucos minutos. Se um render travou ou uma confirmação se perdeu, ela
          reenvia o trabalho ou devolve o valor, sem repetir nenhuma das duas coisas.
        </p>
        <p>
          <strong>O arquivo de um desconhecido nunca roda junto da API.</strong> Um .blend pode
          conter código. O worker recebe só links temporários para baixar a cena e enviar os quadros.
        </p>
        <p>
          <strong>O preço vem de uma medição.</strong> Adivinhar o tempo pela quantidade de polígonos
          erra muito. Renderizar três quadros custa pouco e mostra quanto a cena realmente leva.
        </p>
      </div>
    </ContentPage>
  );
}
