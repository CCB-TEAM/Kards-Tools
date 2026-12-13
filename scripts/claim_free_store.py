NAME = "领取商店免费内容"
DESCRIPTION = "扫描 /store/v2/ 中价格为 0（任意货币）的可领取商品并自动领取"

from kards_tools.kards_api import claim_free_store_offer, extract_free_offers


async def run(ctx):
    store = await ctx.get("/store/v2/", params={"provider": "xsolla"})
    free_offers = [o for o in extract_free_offers(store) if o["claimable"]]

    if not free_offers:
        ctx.log("商店暂无可领取的免费内容")
        return {"claimed": 0}

    claimed = 0
    for offer in free_offers:
        currencies = ",".join(offer.get("freeCurrencies") or [])
        ctx.log(f"正在领取: {offer['title']} (offerId={offer['offerId']}, free={currencies})")
        await claim_free_store_offer(
            ctx.jwt,
            offer["offerId"],
            offer["groupId"],
            offer["group"],
            ctx.settings,
            free_currencies=offer.get("freeCurrencies"),
        )
        claimed += 1

    ctx.log(f"完成，共领取 {claimed} 项商店免费内容")
    return {"claimed": claimed}
