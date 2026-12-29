import { Link } from "react-router-dom";
import { ContentPage } from "../components/site/ContentPage";
import { HowItWorks } from "../components/site/HowItWorks";
import { useAppConfig } from "../context/AppConfigContext";
import { formatBytes, formatHoursPt } from "../utils/format";

export function HowItWorksPage() {
  const { config } = useAppConfig();

  return (
    <ContentPage title="Como funciona" lead="Do arquivo .blend aos quadros prontos, em quatro etapas.">
      <HowItWorks />

      <div className="prose section">
        <h2>Antes de enviar</h2>
        <ul>
          <li>Use o motor de renderização Cycles e defina uma câmera ativa.</li>
          <li>Empacote as texturas em File &gt; External Data &gt; Pack Resources.</li>
          <li>
            O arquivo pode ter até {formatBytes(config.max_upload_size_bytes)} e {config.max_frames}{" "}
            quadros.
          </li>
          <li>Simulações de física precisam estar com o cache dentro do arquivo.</li>
        </ul>

        <h2>O que verificamos</h2>
        <p>
          O diagnóstico abre a cena no Blender, sem executar scripts do arquivo, e lista o que
          impediria o render: textura faltando, câmera ausente, motor errado ou quadros demais. Você
          descobre o problema antes de pagar.
        </p>

        <h2>De onde vem o preço</h2>
        <p>
          Em animações, renderizamos o primeiro, o do meio e o último quadro. O tempo deles define o
          valor do restante, e os três já entram na sua entrega. Em imagens únicas, a prévia sai com
          25% do tamanho e o tempo total é projetado a partir dela.
        </p>

        <h2>Se algo der errado</h2>
        <p>
          Se o render falhar, o valor é devolvido sem você precisar pedir. Se a cena demorar mais que
          o teto contratado, o trabalho para e os quadros prontos ficam disponíveis para baixar.
        </p>

        <h2>Prazo dos arquivos</h2>
        <p>
          O .blend e os quadros ficam guardados por até {formatHoursPt(config.retention_hours)} e
          depois são apagados.
        </p>

        <p>
          <Link to="/#comecar" className="btn btn--primary">
            {config.demo ? "Testar com uma cena pronta" : "Enviar meu arquivo"}
          </Link>
        </p>
      </div>
    </ContentPage>
  );
}
