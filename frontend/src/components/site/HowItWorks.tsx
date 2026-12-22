const STEPS = [
  {
    title: "Envie o arquivo",
    detail: "Lemos o .blend e conferimos câmera, texturas, quadros e motor de renderização.",
  },
  {
    title: "Veja prévias reais",
    detail: "Renderizamos alguns quadros da sua cena e medimos quanto tempo cada um leva.",
  },
  {
    title: "Aprove o preço fechado",
    detail: "O valor sai dessa medição e não muda depois. Você paga com Pix ou créditos.",
  },
  {
    title: "Baixe os quadros",
    detail: "Acompanhe quadro a quadro e receba tudo em .zip, com os quadros da prévia incluídos.",
  },
];

export function HowItWorks() {
  return (
    <ol className="steps-row">
      {STEPS.map((step) => (
        <li key={step.title}>
          <strong>{step.title}</strong>
          <span>{step.detail}</span>
        </li>
      ))}
    </ol>
  );
}
