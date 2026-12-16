// =====================================================================
//  OmniCraft - Bloqueio do Nether e do End por data
// =====================================================================
//
//  O que este arquivo faz:
//    Enquanto a data de liberação não chegar, ninguém entra no Nether
//    nem no End. O jogador recebe uma mensagem dizendo quando abre.
//
//    - O portal do Nether não acende (o fogo acende, o portal não).
//    - O Olho do Ender não encaixa no portal do End.
//    - Se alguém tentar passar por um portal (ou um mod tentar levar
//      o jogador), a viagem é cancelada.
//    - Se mesmo assim alguém aparecer lá dentro, volta para o spawn.
//    - Quando a data chega, o chat avisa todo mundo que liberou.
//
//  COMO MUDAR AS DATAS:
//    1. Troque as datas logo abaixo (formato 'AAAA-MM-DD HH:MM').
//       O horário é o de Recife (UTC-3).
//    2. Salve o arquivo.
//    3. No jogo (como op) ou no console do servidor, digite:  /reload
//       Não precisa reiniciar o servidor.
//
//  Para liberar na hora: coloque uma data que já passou
//  (por exemplo '2026-01-01 00:00') e dê /reload.
//
// =====================================================================


// ---------------------- CONFIGURAÇÃO (pode mexer) ----------------------

// Quando o Nether abre (horário de Recife)
const NETHER_ABRE = '2026-12-23 19:00'

// Quando o End abre (horário de Recife)
const END_ABRE = '2026-12-30 19:00'

// Fuso horário das datas acima, em horas. Recife = -3
const FUSO_HORAS = -3

// Admins (op) podem entrar antes da hora? true = sim, false = não
const ADMIN_PODE_ENTRAR = true

// ------------------- FIM DA CONFIGURAÇÃO (não precisa mexer abaixo) -------------------


// Lista das dimensões bloqueadas. Cada uma tem o id do Minecraft,
// o nome que aparece no chat e a data em que abre.
const DIMENSOES = [
  { id: 'minecraft:the_nether', nome: 'Nether', abre: lerData(NETHER_ABRE) },
  { id: 'minecraft:the_end',    nome: 'End',    abre: lerData(END_ABRE) },
]

// Transforma '2026-12-21 19:00' em um número de milissegundos (horário real)
function lerData(texto) {
  let m = String(texto).trim().match(/^(\d{4})-(\d{1,2})-(\d{1,2})[ T](\d{1,2}):(\d{2})$/)
  if (!m) {
    console.error('[Bloqueio] Data inválida: "' + texto + '". Use o formato AAAA-MM-DD HH:MM. Dimensão fica BLOQUEADA.')
    return Number.MAX_VALUE
  }
  let ano = +m[1], mes = +m[2], dia = +m[3], hora = +m[4], minuto = +m[5]
  return Date.UTC(ano, mes - 1, dia, hora - FUSO_HORAS, minuto)
}

// Mostra a data como '21/12 às 19:00'
function dataBonita(ms) {
  let data = new Date(ms + FUSO_HORAS * 3600000)
  let dois = n => (n < 10 ? '0' : '') + n
  return dois(data.getUTCDate()) + '/' + dois(data.getUTCMonth() + 1) + ' às ' + dois(data.getUTCHours()) + ':' + dois(data.getUTCMinutes())
}

// Mostra quanto falta: '2 dias, 5 h e 30 min'
function quantoFalta(ms) {
  let min = Math.max(1, Math.ceil((ms - Date.now()) / 60000))
  let dias = Math.floor(min / 1440); min -= dias * 1440
  let horas = Math.floor(min / 60); min -= horas * 60
  let partes = []
  if (dias > 0) partes.push(dias + (dias == 1 ? ' dia' : ' dias'))
  if (horas > 0) partes.push(horas + ' h')
  if (min > 0 && dias == 0) partes.push(min + ' min')
  if (partes.length == 1) return partes[0]
  return partes.slice(0, -1).join(', ') + ' e ' + partes[partes.length - 1]
}

// Acha a dimensão bloqueada pelo id. Devolve null se não estiver bloqueada agora.
function bloqueada(id) {
  for (let dimensao of DIMENSOES) {
    if (dimensao.id == String(id) && Date.now() < dimensao.abre) return dimensao
  }
  return null
}

function ehAdmin(player) {
  return ADMIN_PODE_ENTRAR && player.hasPermissions(2)
}

// Mensagem de "ainda está fechado". Tem um intervalo de 3 segundos
// por jogador para não encher o chat enquanto ele fica parado no portal.
const ultimoAviso = {}
function avisar(player, fechada) {
  let chave = String(player.uuid) + fechada.id
  let agora = Date.now()
  if (ultimoAviso[chave] && agora - ultimoAviso[chave] < 3000) return
  ultimoAviso[chave] = agora
  player.tell(Text.red('O ' + fechada.nome + ' ainda está fechado! ')
    .append(Text.gold('Abre dia ' + dataBonita(fechada.abre) + ' (faltam ' + quantoFalta(fechada.abre) + ').')))
}


// 1) Cancela qualquer viagem para uma dimensão bloqueada
//    (portal, mod de teleporte, etc). Vale para mobs e itens também,
//    para ninguém jogar coisas pelo portal.
NativeEvents.onEvent(Java.loadClass('net.neoforged.neoforge.event.entity.EntityTravelToDimensionEvent'), event => {
  let destino = bloqueada(event.dimension.location())
  if (!destino) return
  let viajante = event.entity
  if (viajante.isPlayer() && ehAdmin(viajante)) return
  event.setCanceled(true)
  if (viajante.isPlayer()) avisar(viajante, destino)
})

// 2) Impede o portal do Nether de acender
NativeEvents.onEvent(Java.loadClass('net.neoforged.neoforge.event.level.BlockEvent$PortalSpawnEvent'), event => {
  let nether = bloqueada('minecraft:the_nether')
  if (!nether) return
  let pos = event.pos
  let perto = []
  for (let jogador of event.level.players) {
    if (jogador.distanceToSqr(pos.x, pos.y, pos.z) < 64) perto.push(jogador)
  }
  for (let quem of perto) if (ehAdmin(quem)) return
  event.setCanceled(true)
  for (let alvo of perto) avisar(alvo, nether)
})

// 3) Impede de colocar o Olho do Ender no portal do End
BlockEvents.rightClicked('minecraft:end_portal_frame', event => {
  if (event.item.id != 'minecraft:ender_eye') return
  let end = bloqueada('minecraft:the_end')
  if (!end || ehAdmin(event.player)) return
  avisar(event.player, end)
  event.cancel()
})

// 4) Rede de segurança + aviso de liberação (roda a cada 2 segundos)
let ticks = 0
const jaEstavaAberta = {}
ServerEvents.tick(event => {
  if (++ticks % 40 != 0) return
  let server = event.server

  // Quem estiver dentro de uma dimensão fechada volta para o spawn
  for (let player of server.players) {
    let ondeEsta = bloqueada(player.level.dimension.location())
    if (!ondeEsta || ehAdmin(player)) continue
    let mundo = server.overworld()
    let spawn = mundo.sharedSpawnPos
    player.teleportTo(mundo, spawn.x + 0.5, spawn.y, spawn.z + 0.5, player.yRot, player.xRot)
    avisar(player, ondeEsta)
  }

  // Avisa todo mundo quando uma dimensão abre
  for (let dim of DIMENSOES) {
    let aberta = Date.now() >= dim.abre
    if (jaEstavaAberta[dim.id] === false && aberta) {
      server.tell(Text.green('O ' + dim.nome + ' foi liberado! Boa sorte, aventureiros!').bold())
    }
    jaEstavaAberta[dim.id] = aberta
  }
})

// 5) Ao entrar no servidor, o jogador vê o que ainda está fechado
PlayerEvents.loggedIn(event => {
  for (let proxima of DIMENSOES) {
    if (Date.now() < proxima.abre) {
      event.player.tell(Text.gray(proxima.nome + ' abre dia ' + dataBonita(proxima.abre) + ' (faltam ' + quantoFalta(proxima.abre) + ').'))
    }
  }
})

// Mostra no console do servidor as datas que foram lidas (para conferir)
for (const conferir of DIMENSOES) {
  console.info('[Bloqueio] ' + conferir.nome + ' abre ' + dataBonita(conferir.abre) + (Date.now() < conferir.abre ? ' (fechado agora)' : ' (já está aberto)'))
}
