package com.nocudo.astro.domain

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class VoiceCommandRouterTest {

    @Test
    fun `routes direct app open requests locally`() {
        assertEquals(
            VoiceCommand.OpenApp("YouTube", ""),
            VoiceCommandRouter.route("Astro, abre YouTube"),
        )
        assertEquals(
            VoiceCommand.OpenApp("YouTube Music", ""),
            VoiceCommandRouter.route("Oye Astro, abre YouTube Music"),
        )
        assertEquals(
            VoiceCommand.OpenApp("YouTube Music", ""),
            VoiceCommandRouter.route("Astro pon música"),
        )
        assertEquals(
            VoiceCommand.OpenApp("YouTube Music", ""),
            VoiceCommandRouter.route("Astro pon música en YouTube Music"),
        )
        assertEquals(
            VoiceCommand.OpenApp("WhatsApp", ""),
            VoiceCommandRouter.route("Astro abre wasap"),
        )
    }

    @Test
    fun `routes in-app search requests cleanly`() {
        assertEquals(
            VoiceCommand.OpenApp("YouTube", "Coldplay"),
            VoiceCommandRouter.route("Astro, busca Coldplay en YouTube"),
        )
        assertEquals(
            VoiceCommand.OpenApp("Spotify", "Daft Punk"),
            VoiceCommandRouter.route("Astro abre Spotify y pon Daft Punk"),
        )
    }

    @Test
    fun `routes dynamic installed app when matcher confirms it`() {
        val cmd = VoiceCommandRouter.route("Astro abre Notion") { q -> q.equals("notion", ignoreCase = true) }
        assertEquals(VoiceCommand.OpenApp("notion", ""), cmd)

        val unknownCmd = VoiceCommandRouter.route("Astro abre la ventana rara") { false }
        assertTrue(unknownCmd is VoiceCommand.SendToNode)
    }

    @Test
    fun `keeps AI coding and summary tasks routed to Antigravity instead of local app launch`() {
        val summaryCmd = VoiceCommandRouter.route("Astro abre YouTube y resume el video")
        assertTrue(summaryCmd is VoiceCommand.SendToNode)

        val codeCmd = VoiceCommandRouter.route("Astro abre el archivo app.py y arregla el bug")
        assertTrue(codeCmd is VoiceCommand.SendToNode)
    }

    @Test
    fun `routes explicit PC targets and status queries`() {
        assertEquals(
            VoiceCommand.QueryStatus(TargetNode.DEFAULT),
            VoiceCommandRouter.route("Oye Astro cómo vas"),
        )
        assertEquals(
            VoiceCommand.QueryStatus(TargetNode.MIGUEL2),
            VoiceCommandRouter.route("Astro dime el estado en miguel2"),
        )
        val toServer = VoiceCommandRouter.route("Astro ejecuta los tests en el servidor") as VoiceCommand.SendToNode
        assertEquals(TargetNode.MIGUEL2, toServer.node)
        assertEquals(true, toServer.newConversation)

        val currentChat = VoiceCommandRouter.route("Astro en este chat revisa el error en miguel") as VoiceCommand.SendToNode
        assertEquals(TargetNode.MIGUEL, currentChat.node)
        assertEquals(false, currentChat.newConversation)
    }

    @Test
    fun `routes mobile agy targets s24 a54 and local`() {
        assertEquals(
            VoiceCommand.QueryStatus(TargetNode.S24),
            VoiceCommandRouter.route("Astro dime el estado en s24"),
        )
        val toA54 = VoiceCommandRouter.route("Astro revisa el repo en a54") as VoiceCommand.SendToNode
        assertEquals(TargetNode.A54, toA54.node)
        assertEquals("revisa el repo", toA54.prompt)

        val toLocalCel = VoiceCommandRouter.route("Astro corre un script en este celular") as VoiceCommand.SendToNode
        assertEquals(TargetNode.LOCAL, toLocalCel.node)
        assertEquals("corre un script", toLocalCel.prompt)

        val toAgy = VoiceCommandRouter.route("Astro ejecuta git status en agy") as VoiceCommand.SendToNode
        assertEquals(TargetNode.LOCAL, toAgy.node)
        assertEquals("ejecuta git status", toAgy.prompt)

        assertEquals(
            VoiceCommand.OpenApp("Termux", ""),
            VoiceCommandRouter.route("Astro abre Termux"),
        )
    }

    @Test
    fun `rejects filler words and cancel commands`() {
        assertEquals(VoiceCommand.Cancel, VoiceCommandRouter.route("Astro cancelar"))
        assertEquals(VoiceCommand.Cancel, VoiceCommandRouter.route("no no"))
        assertEquals(VoiceCommand.OpenAstroHome, VoiceCommandRouter.route("Astro abrir astro"))
    }

    @Test
    fun `routes offline Vosk Spanish phonetic spellings to native apps`() {
        assertEquals(VoiceCommand.OpenApp("YouTube", ""), VoiceCommandRouter.route("Astro abre yutu"))
        assertEquals(VoiceCommand.OpenApp("YouTube Music", ""), VoiceCommandRouter.route("Astro abre yutu musica"))
        assertEquals(VoiceCommand.OpenApp("WhatsApp", ""), VoiceCommandRouter.route("Astro abre guasap"))
        assertEquals(VoiceCommand.OpenApp("Spotify", ""), VoiceCommandRouter.route("Astro abre espotifai"))
        assertEquals(VoiceCommand.OpenApp("Chrome", ""), VoiceCommandRouter.route("Astro abre crom"))
        assertEquals(VoiceCommand.OpenApp("TikTok", ""), VoiceCommandRouter.route("Astro abre tic toc"))
        assertEquals(VoiceCommand.OpenApp("Termux", ""), VoiceCommandRouter.route("Astro abre termus"))
        assertEquals(VoiceCommand.OpenApp("Facebook", ""), VoiceCommandRouter.route("Astro abre feisbuk"))
    }
}
