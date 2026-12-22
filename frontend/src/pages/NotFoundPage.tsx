import { Link } from "react-router-dom";
import { ContentPage } from "../components/site/ContentPage";

export function NotFoundPage() {
  return (
    <ContentPage
      title="Página não encontrada"
      lead="O endereço pode ter sido digitado errado ou a página pode ter mudado de lugar."
    >
      <Link to="/" className="btn btn--primary">
        Ir para o início
      </Link>
    </ContentPage>
  );
}
