import { ContentPage } from "../components/site/ContentPage";
import { Faq } from "../components/site/Faq";

export function FaqPage() {
  return (
    <ContentPage title="Dúvidas frequentes" lead="Arquivos, preço, pagamento e prazos.">
      <Faq />
    </ContentPage>
  );
}
