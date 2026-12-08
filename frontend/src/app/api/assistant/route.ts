import { NextRequest, NextResponse } from "next/server";

export async function POST(req: NextRequest) {
  try {
    const { message, sessionId } = await req.json();

    if (!message || typeof message !== "string") {
      return NextResponse.json(
        { error: "Le message est requis." },
        { status: 400 }
      );
    }

    const webhookUrl =
      process.env.N8N_WEBHOOK_URL ||
      "http://n8n:5678/webhook/assistant-parcelle";
    const webhookToken = process.env.N8N_WEBHOOK_TOKEN;
    if (!webhookToken) {
      return NextResponse.json(
        { error: "N8N_WEBHOOK_TOKEN non configuré côté serveur." },
        { status: 500 }
      );
    }
    const response = await fetch(webhookUrl, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-AKAL-Token": webhookToken,
      },
      body: JSON.stringify({
        message,
        sessionId: sessionId || "akal-web-session",
      }),
    });

    if (!response.ok) {
      return NextResponse.json(
        { error: `Erreur n8n (${response.status})` },
        { status: response.status }
      );
    }

    const data = await response.json();
    const reply =
      data.output ||
      data.text ||
      (Array.isArray(data) && data[0]?.output) ||
      "Aucune réponse reçue de l'assistant.";

    return NextResponse.json({ output: reply });
  } catch (error) {
    console.error("Erreur proxy assistant AKAL:", error);
    return NextResponse.json(
      { error: "Impossible de joindre l'assistant IA." },
      { status: 500 }
    );
  }
}