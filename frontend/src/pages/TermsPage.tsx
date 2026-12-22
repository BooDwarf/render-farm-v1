import { Link } from "react-router-dom";
import { ContentPage } from "../components/site/ContentPage";
import { useAppConfig } from "../context/AppConfigContext";
import { formatHoursPt } from "../utils/format";

export function TermsPage() {
  const { config } = useAppConfig();

  return (
    <ContentPage title="Termos de uso" lead="As regras do serviço, em linguagem direta." prose>
      {config.demo && (
        <>
          <h2>Demonstração</h2>
          <p>
            Este site é uma demonstração de portfólio. Nenhum valor é cobrado, os créditos são
            fictícios e não têm valor em dinheiro, e os pedidos podem ser apagados a qualquer
            momento. As condições abaixo descrevem como o serviço completo funciona.
          </p>
        </>
      )}

      <h2>Seu conteúdo</h2>
      <p>
        A cena e os quadros continuam sendo seus. Usamos o arquivo apenas para fazer o diagnóstico, as
        prévias e o render que você pediu. Envie somente arquivos que você tem direito de usar.
      </p>

      <h2>Preço e pagamento</h2>
      <p>
        O valor aprovado é o valor final do pedido. O render começa depois da confirmação do
        pagamento.
      </p>

      <h2>Devolução</h2>
      <p>
        Se o render falhar, o valor é devolvido pelo mesmo meio de pagamento. Se o teto de tempo for
        atingido, os quadros prontos são entregues. A regra completa está em{" "}
        <Link to="/precos">Preços</Link>.
      </p>

      <h2>Prazo para baixar</h2>
      <p>
        Os quadros ficam disponíveis por até {formatHoursPt(config.retention_hours)}. Depois disso não
        é possível recuperá-los.
      </p>

      <h2>Uso indevido</h2>
      <p>
        Não envie arquivos feitos para atacar o serviço ou terceiros. Podemos limitar ou cancelar
        pedidos que façam isso.
      </p>

      <h2>Marcas</h2>
      <p>
        Serviço independente, sem vínculo com a Blender Foundation. Blender é marca de seus
        respectivos donos.
      </p>
    </ContentPage>
  );
}
