<p align="center"><img src="custom_components/ha_butler/brand/icon@2x.png" width="128" alt="HA Butler"></p>

# HA Butler

Un assistente AI che vive dentro Home Assistant. Gli parli dalla barra laterale e lui legge i sensori, crea automazioni e dashboard e ti guida nell'aggiunta dei dispositivi. **Ogni modifica ti viene mostrata prima e si applica solo quando premi "Approva".**

## Installazione in un passo (con l'abbonamento Claude)

Per Home Assistant OS o Supervised, versione 2026.12 o successiva. Non serve HACS.

1. **[Apri l'add-on HA Butler nel tuo Home Assistant](https://my.home-assistant.io/redirect/supervisor_addon/?addon=a2c95475_ha_butler_claude_code&repository_url=https%3A%2F%2Fgithub.com%2Fnazarenodistefano%2Fha-butler)**, conferma l'aggiunta del repository, premi **Installa** e poi **Avvia**.
2. Aspetta un minuto: l'add-on installa HA Butler e gli strumenti di ha-mcp e **riavvia Home Assistant da solo, una volta**.
3. Compare la notifica *"Nuovo dispositivo rilevato: HA Butler"*. Premi **Configura**, apri il link **Accedi a Claude**, autorizza con il tuo account e incolla il codice.

Fatto: apri **Butler** nella barra laterale e scrivi cosa ti serve.

Le nuove versioni compaiono in *Impostazioni > Aggiornamenti*: premi **Installa** e poi conferma il riavvio che ti viene proposto. Vale anche se hai installato da HACS.

## Come funziona

- **Pannello "Butler"** nella barra laterale (solo amministratori): chat, anteprima di ogni modifica, pulsanti Approva / Rifiuta.
- **Si collega al tuo abbonamento o a un modello locale**:

| Provider | Cosa serve | Note |
| --- | --- | --- |
| Abbonamento Claude (Pro/Max) | Add-on "HA Butler Claude Code" (Home Assistant OS o Supervised) | Accedi al tuo account Claude dalla configurazione di HA Butler, senza terminale |
| Piano ChatGPT | Account ChatGPT | Pulsante "Continue with ChatGPT" durante la configurazione |
| Modello locale | Ollama, LM Studio, vLLM o simili | Indirizzo compatibile OpenAI, es. `http://192.168.1.10:11434/v1` |
| Claude o OpenAI con API key | Una API key | Alternativa a consumo |

- **Strumenti di [ha-mcp](https://github.com/homeassistant-ai/ha-mcp)** (open source, MIT): circa 87 strumenti per automazioni, script, scene, helper, dashboard, integrazioni, dispositivi, storico e log. **Non serve installarlo a parte**: lo installa l'add-on, oppure lo scarica HA Butler al primo avvio, e si configura da solo (solo in locale, senza accesso remoto) con un utente "HA Butler" senza password, che puoi eliminare da *Impostazioni > Persone > Utenti*. Se ce l'hai già, per esempio da HACS, HA Butler usa il tuo e non lo modifica.
- **Senza ha-mcp** funziona lo stesso, ma solo con l'API Assist integrata: legge gli stati e comanda i dispositivi, non modifica la configurazione.

### Cosa richiede approvazione

| Tipo di strumento | Esempi | Approvazione |
| --- | --- | --- |
| Lettura | stati, storico, configurazione esistente, ricerca | Mai |
| Comandi ai dispositivi | accendi, spegni, luminosità, termostato, tapparelle | No: partono subito e compaiono nel riquadro *Azioni eseguite*. Puoi chiedere la conferma anche per questi nelle opzioni |
| Serrature e allarmi | apri la porta, disattiva l'allarme | Sempre |
| Tutto il resto | automazioni, dashboard, integrazioni, servizi, riavvio | Sempre |

Le approvazioni sono applicate dentro Home Assistant per tutti i provider, anche quando il modello è Claude Code.

## Altre installazioni (ChatGPT, modello locale, API key, Home Assistant Container)

1. In HACS aggiungi questo repository come *Custom repository* (categoria Integration) e installa **HA Butler**, poi **riavvia Home Assistant**.
2. *Impostazioni > Dispositivi e servizi > Aggiungi integrazione > HA Butler* e scegli il provider.
3. Apri **Butler** nella barra laterale: se serve, un riquadro ti chiede un ultimo riavvio per attivare ha-mcp.

Se usi HACS, l'add-on non tocca la copia di HACS. Per non installare nulla dall'add-on disattiva l'opzione *Installa HA Butler in Home Assistant*.

## Sviluppo

```bash
pip install -r requirements_test.txt
pytest -q
pytest -q -p no:homeassistant -o asyncio_mode=auto ha_butler_claude_code/tests
```

## Stato

Versione 0.4: installazione in un passo dall'add-on, chat che resta tra le pagine, abbonamento Claude, piano ChatGPT, modelli locali. In arrivo: anteprima con differenze rispetto alla versione attuale, annulla, conversazioni salvate.

Licenza MIT. ha-mcp è un progetto separato di homeassistant-ai, con licenza MIT.
