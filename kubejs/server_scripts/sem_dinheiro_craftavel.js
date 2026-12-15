// OmniCraft: dinheiro (R$) só existe pelo banco, por quests e por trocas entre jogadores.
// Remove toda receita que cria moedas ou notas (MineBank e Lightman's Currency)
// e as receitas da Coin Mint. Drops e loot de moedas ficam desligados em
// config/lightmanscurrency-common.txt ([loot.entities] e [loot.chests] enabled=false).
ServerEvents.recipes(event => {
  event.remove({ output: /^minebank:(moeda|nota)_/ })
  event.remove({ output: /^lightmanscurrency:coin(pile|block)?_/ })
  event.remove({ output: 'lightmanscurrency:coinmint' })
  event.remove({ type: 'lightmanscurrency:coin_mint' })
})
