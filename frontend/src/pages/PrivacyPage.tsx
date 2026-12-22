import { ContentPage } from "../components/site/ContentPage";
import { useAppConfig } from "../context/AppConfigContext";
import { formatHoursPt } from "../utils/format";

export function PrivacyPage() {
  const { config } = useAppConfig();

  return (
    <ContentPage title="Privacidade" lead="Quais dados o site guarda, para quê e por quanto tempo." prose>
      <h2>O que guardamos</h2>
      <ul>
        {config.demo ? (
          <li>
            <strong>Nenhum dado pessoal de cadastro.</strong> A demonstração não pede nome, e-mail nem
            documento. As contas demo usam um endereço inventado.
          </li>
        ) : (
          <>
            <li>
              <strong>Seu e-mail</strong>,{" "}
              {config.email_enabled
                ? "para enviar o link do pedido e os avisos."
                : "que vai na cobrança do Pix."}
            </li>
            <li>
              <strong>O .blend e os quadros</strong>, por até {formatHoursPt(config.retention_hours)}.
            </li>
            <li>
              <strong>Dados do pagamento</strong>: valor, situação e código da cobrança. Quem processa
              o Pix é o Mercado Pago.
            </li>
          </>
        )}
        <li>
          <strong>Dados do pedido</strong>: nome do arquivo, quantidade de quadros, tempos e valores.
        </li>
        <li>
          <strong>Um código derivado do seu IP</strong>, para limitar abusos. Em contas, guardamos
          também o começo do endereço, para identificar a sessão. O IP completo não vai para o banco.
        </li>
      </ul>

      <h2>No seu navegador</h2>
      <ul>
        <li>Um cookie de sessão, criado só quando você entra em uma conta.</li>
        <li>
          Uma lista dos seus últimos pedidos, para você conseguir voltar a eles. Dá para apagá-la em
          Retomar pedido.
        </li>
      </ul>
      <p>O site não usa cookies de publicidade nem ferramentas de rastreamento.</p>

      <h2>Quem mais recebe dados</h2>
      <p>
        A hospedagem do site pode registrar o seu endereço IP nos próprios logs, como em qualquer
        site. Não vendemos nem cedemos dados.
      </p>
    </ContentPage>
  );
}
