# Astro — Antigravity Assistant (Desktop HUD)

Asistente flotante siempre visible y **controlado 100% por voz ("Astro")** para **Antigravity Desktop (normal, sin CLI)** en Windows 11.

## Funciones principales

- **Activación manos libres por voz (`"Astro"`)**:
  - Escucha pasiva **100% offline** mediante Vosk (`vosk-model-small-es-0.42`) esperando **"Astro"** (o *"Oye Astro"*, *"Hey Astro"*, *"Hola Astro"*).
  - Al escuchar **"Astro"**, suena un timbre corto de escucha, el icono flotante pulsa en cian/violeta, captura tu instrucción con **pre-buffer de 400 ms** y detección automática de silencio (VAD adaptativo), y la ejecuta sin tocar teclado ni mouse.
- **Comandos de voz soportados**:

| Dices... | Qué hace Astro |
| :--- | :--- |
| **"Astro, [tu instrucción]"** | Envía el prompt directo a Antigravity Desktop y confirma con timbre |
| **"Astro, nuevo chat [instrucción]"** | Abre una nueva conversación en Antigravity y envía el prompt |
| **"Astro, ¿cómo vas?"** / **"estado"** | Lee en voz alta (español) qué está ejecutando o si ya terminó todo |
| **"Astro, ver plan"** / **"abrir plan"** | Expande la ventana y abre el Plan en Markdown |
| **"Astro, abrir Antigravity"** | Trae al frente la ventana de Antigravity Desktop |
| **"Astro, abrir Astro"** / **"minimiza"** | Expande o minimiza Astro al icono flotante |
| **"Astro, cancelar"** | Cancela la escucha |

- **Monitor en tiempo real por proyecto**: muestra la última conversación de cada proyecto con botón `▾ +N` para desplegar el resto, estado en vivo del modelo (`Pensando...`, `Comando: ...`, `Editando: ...`, `Agente: ...`, `✓ Terminó`), lista de tareas y subagentes.
- **Visor de Plan integrado y alertas**: timbre sintetizado + notificación nativa de Windows 11 cuando termina una conversación o queda un plan/pregunta pendiente.
- **Siempre encima + Icono flotante**: al desenfocar se minimiza a un icono `58×58` (anillo giratorio cian si hay actividad, marco verde esmeralda si todo terminó, pulso cian/violeta cuando Astro te está escuchando).
- **Inicio con Windows fácilmente removible**: desde **Configuración → Abrir al iniciar Windows**, la bandeja del sistema o `Quitar_Inicio_Windows.bat` / `Activar_Inicio_Windows.bat`.
- **Actualización automática vía GitHub**: al iniciarse, Astro consulta `Nocudo/Astro-Antigravity-Assistant` (`main`), descarga e instala nuevas versiones automáticamente (preservando `.venv`, `models/` y tu configuración) y se reinicia con la versión actualizada para mantener varios dispositivos sincronizados.

## Uso rápido

- **Abrir manualmente**: doble clic en `Antigravity Assistant.lnk` o `Iniciar_Asistente.vbs`.
- **Pausar/activar escucha «Astro»**: botón de onda sonora en la barra superior o clic derecho en la bandeja → `Escucha por voz "Astro"`.
- **Ocultar / Mostrar**: `Ctrl + Alt + A`.
- **Dictado manual**: botón de micrófono o `Alt + M`.
