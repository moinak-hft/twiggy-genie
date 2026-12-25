"""One conversational turn. All commerce actions go through the authenticated MCP client."""

import asyncio
import re
import secrets
import time
from dataclasses import dataclass, field

import httpx

from .discovery import conflict_in_request, resolved, separate_kitchen
from .hinglish import confirms, normalize
from .intent import FOODS, NUMBER, Intent, Language, count, extract, unsafe_request

PROBLEMS = {
    "delivery_limit": "That dish would miss your active delivery limit. Try a faster option.",
    "over_budget": "That would exceed your budget. Would you like something cheaper?",
    "allergen_conflict": "This conflicts with a saved allergy. Can I suggest an alternative?",
    "diet_conflict": "That dish conflicts with your dietary profile. Try another dish.",
    "empty_cart": "Your cart is empty. What would you like to eat?",
    "too_late_to_cancel": "This order has already left the kitchen and can’t be cancelled.",
    "different_restaurant": "One kitchen per order. Finish your cart or clear it before switching.",
    "invalid_quantity": "Choose a quantity between 1 and 100.",
    "cart_changed_refresh_first": "Your cart changed. Please review it and try again.",
    "unknown_line": "That item is no longer in the cart.",
    "order_not_found": "I couldn’t find an order for this account.",
    "preview_changed": "Your cart or profile changed. Please review your order again.",
    "confirmation_expired": "That preview expired. Please review your order again.",
    "invalid_confirmation": "That preview is no longer valid. Please review your order again.",
}


@dataclass
class Conversation:
    wish: Intent = field(default_factory=Intent)
    choices: list = field(default_factory=list)
    approval: dict | None = None
    order_id: str | None = None
    touched: float = field(default_factory=time.monotonic)
    busy: bool = False
    hinglish: bool = False


class Refusal(Exception):
    """Contains only text suitable for the viewer."""


class Agent:
    def __init__(
        self,
        session,
        language: Language,
        state: Conversation,
        catalog,
        emit,
        profile,
        limits,
        history,
    ):
        self.session, self.language = session, language
        self.state, self.catalog, self.emit = state, catalog, emit
        self.profile = profile
        self.limits, self.history = limits, history

    def local(self, en, hi):
        return hi if self.state.hinglish else en

    def restrictions(self):
        return self.limits.tighten(self.state.wish)

    def say(self, text):
        self.emit("text", text)

    async def call(self, name, **args):
        started = time.monotonic()
        public = {
            k: v for k, v in args.items() if "confirmation" not in k and k != "limits"
        }
        self.emit("tool", {"name": name, "args": public})
        result = await self.session.call_tool(name, args)
        elapsed = round((time.monotonic() - started) * 1000)
        self.emit("result", {"name": name, "ms": elapsed, "ok": not result.isError})
        if result.isError:
            error = " ".join(getattr(c, "text", "") for c in result.content)
            if self.state.hinglish and any(
                code in error
                for code in (
                    "allergen_conflict",
                    "diet_conflict",
                    "over_budget",
                    "delivery_limit",
                )
            ):
                raise Refusal(
                    "Yeh dish aapki diet, allergy, budget ya time limit se match nahi karti. Koi aur dish try karein?"
                )
            raise Refusal(
                next(
                    (msg for key, msg in PROBLEMS.items() if key in error),
                    "That request couldn’t be completed. Check your cart and try again.",
                )
            )
        data = result.structuredContent
        if name in ("view_cart", "add_to_cart"):
            self.emit("cart", data)
        return data

    def validate(self, items):
        limits = self.restrictions()
        total = 0
        for did, qty in items.items():
            d = self.catalog.dishes.get(did)
            if not d or not 1 <= qty <= 100:
                raise Refusal(
                    self.local(
                        "Please select an available dish and a quantity from 1 to 100.",
                        "Menu se dish aur 1 se 100 ke beech quantity chuniye.",
                    )
                )
            restaurant = self.catalog.restaurants[d.restaurant_id]
            reason = limits.conflict(d, self.profile, restaurant)
            if reason:
                raise Refusal(
                    self.local(
                        PROBLEMS[reason],
                        "Yeh dish diet, allergy ya time limit se match nahi karti. Koi aur dish try karein?",
                    )
                )
            total += d.price * qty
        cap = limits.cap(self.profile)
        if total > cap:
            raise Refusal(
                self.local(
                    f"That would cost ₹{total}, above your ₹{cap} limit. Would you like a cheaper option?",
                    f"₹{total} ka total aapki ₹{cap} limit se zyada hai. Sasta option dikhaun?",
                )
            )

    async def review(self):
        preview = await self.call("preview_order")
        self.validate({line["dish_id"]: line["quantity"] for line in preview["items"]})
        self.prompt(preview, {"confirmation_id": preview.pop("confirmation_id")})

    def prompt(self, summary, keys):
        ticket = secrets.token_urlsafe(18)
        self.state.approval = {"ticket": ticket, "keys": keys}
        second = "second_confirmation_id" in keys
        self.emit(
            "preview",
            {
                **summary,
                "review": ticket,
                "second": second,
                "limits": self.restrictions().model_dump(),
            },
        )
        if self.state.hinglish:
            prefix = (
                "₹2,000 se zyada hai, ek baar aur confirm karein. " if second else ""
            )
            self.say(
                f"{prefix}₹{summary['total']} ka order place karun? Confirm karne ke liye “haan”, warna “nahi” boliye."
            )
            return
        prefix = "One more check for totals above ₹2,000. " if second else ""
        self.say(
            f"{prefix}Place this simulated order for ₹{summary['total']}? Reply “yes” to confirm or “no” to keep editing."
        )

    async def confirm(self, pending, ticket):
        if not pending or pending["ticket"] != ticket:
            raise Refusal(
                self.local(
                    "Please review the current cart first. I need a fresh confirmation for that preview.",
                    "Pehle cart ka naya preview dekhiye, phir confirm kijiye.",
                )
            )
        keys = pending["keys"]
        placed = await self.call("place_order", **keys)
        challenge = placed.pop("second_confirmation_id", None)
        if placed["status"] == "REQUIRES_SECOND_CONFIRMATION":
            keys["second_confirmation_id"] = challenge
            self.prompt(placed, keys)
            return
        self.state.order_id = placed["order_id"]
        self.state.choices = []
        self.state.wish = Intent()
        self.emit("order", placed)
        self.say(
            self.local(
                f"Order placed for ₹{placed['total']}. I’ll keep you updated here.",
                f"₹{placed['total']} ka order place ho gaya. Updates yahin milenge.",
            )
        )
        await self.call("view_cart")

    async def edit(self, cart, dish_id, qty, replace_id=None, remove=False):
        items = {line["dish_id"]: line["quantity"] for line in cart["items"]}
        if remove:
            items.pop(dish_id, None)
        else:
            items.pop(replace_id, None)
            items[dish_id] = items.get(dish_id, 0) + qty
            self.validate(items)
        args = {
            "dish_id": dish_id,
            "quantity": qty,
            "expected_version": cart["version"],
        }
        if replace_id:
            args["replace_id"] = replace_id
        if remove:
            args["remove"] = True
        else:
            args["limits"] = self.restrictions().model_dump(exclude_defaults=True)
        updated = await self.call("add_to_cart", **args)
        self.say(
            self.local(
                f"Cart updated. Your total is ₹{updated['total']}. ",
                "Cart update ho gaya. ",
            )
            if updated["items"]
            else self.local("Your cart is empty.", "Cart khaali hai.")
        )
        if updated["items"]:
            await self.review()

    def target(self, cart, text):
        lines = cart["items"]
        if len(lines) == 1 and (
            not text.startswith(("remove ", "swap ", "replace ", "switch "))
            or re.search(r"\b(it|this|that|item|one|dish)\b", text)
        ):
            return lines[0]
        named = [
            line
            for line in lines
            if line["dish_id"].lower() in text
            or any(
                len(word) > 2 and word in text for word in line["name"].lower().split()
            )
        ]
        if len(named) != 1:
            raise Refusal(
                self.local("Which dish should I change?", "Kaunsi dish badalni hai?")
                if lines
                else self.local(
                    "Which dish should I add first?", "Pehle kaunsi dish add karun?"
                )
            )
        return named[0]

    async def interpret(self, text):
        try:
            parsed = extract(text)
        except ValueError as exc:
            raise Refusal(
                "Please check your budget, time and quantity. I can handle up to 100 portions."
            ) from exc
        direct = resolved(text, parsed)
        proposal = None
        if self.language.model and not direct:
            self.emit("model", self.language.model)
            try:
                async with asyncio.timeout(45):
                    proposal = await self.language.parse(text, self.state.wish)
            except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError):
                pass
        if direct:
            self.emit("model", "Direct search · rules")
        elif proposal is None:
            self.emit("model", "Quick search · rules")
        try:
            p = extract(text, proposal) if proposal else parsed
        except ValueError as exc:
            raise Refusal(
                "Please check your budget, time and quantity. I can handle up to 100 portions."
            ) from exc
        old = self.state.wish
        p.avoid = sorted(set(p.avoid + old.avoid))
        p.veg |= old.veg
        p.jain |= old.jain
        # A model guess alone must never relax a previous ceiling.
        if (
            old.budget
            and (not p.budget or p.budget > old.budget)
            and not re.search(r"(?:₹|budget|under|within|up to|rs\.?)\s*\d+", text)
        ):
            p.budget = old.budget
        if old.minutes and not re.search(r"\d+\s*min", text):
            p.minutes = old.minutes
        if p.kind == "refine":
            if not p.dish and not p.cuisine:
                p.dish, p.cuisine = old.dish, old.cuisine
            if p.heat == "any":
                p.heat = old.heat
        active = self.limits.tighten(p)
        p = p.model_copy(update=active.model_dump())
        self.state.wish = p
        self.emit("limits", p.model_dump())
        return p, proposal is not None, direct

    def show(self, matches):
        self.state.choices = [
            {
                **d,
                "restaurant": m["restaurant"]["name"],
                "cuisine": m["restaurant"]["cuisine"],
            }
            for m in matches
            for d in m["dishes"]
        ]
        self.emit("choices", self.state.choices)

    async def search(self, text, cart, swap=None):
        text, kitchen = separate_kitchen(text, self.catalog.restaurants.values())
        wish, ai, direct = await self.interpret(text)
        if wish.kind in {"help", "clarify"}:
            self.state.choices = []
        if wish.kind == "help":
            self.say(
                "I can find dishes, edit your cart and track an order. Try “Spicy vegetarian food under ₹300 in 30 minutes”."
            )
            return
        if wish.kind == "clarify" and not kitchen:
            self.say(
                self.local(
                    "What sounds good right now — something spicy, a light meal, or dessert?",
                    "Aapko kya pasand hai — kuch teekha, halka ya meetha?",
                )
            )
            return
        remaining = min(cart["budget"], wish.budget or cart["budget"]) - cart["total"]
        prefs = {
            "dish": wish.dish,
            "avoid": wish.avoid,
            "jain": wish.jain,
            "sort": wish.sort,
            "max_spice": 2 if wish.heat == "mild" else 5,
        }
        qty = wish.quantity
        similar = False
        if swap:
            qty = swap["quantity"]
            remaining += swap["unit_price"] * qty
            prefs["replacing"] = swap["dish_id"]
            similar = bool(
                re.fullmatch(
                    r"(?:(?:something|a bit|make it|anything) )?(?:less spicy|milder|cheaper)(?: please)?",
                    text,
                )
            )
            if similar:
                original = self.catalog.dishes[swap["dish_id"]]
                wish.cuisine = self.catalog.restaurants[original.restaurant_id].cuisine
                prefs["dish"] = next(
                    (word for word in FOODS if word in original.name.casefold()), ""
                )
            if "less spicy" in text:
                prefs["max_spice"] = (
                    self.catalog.dishes[swap["dish_id"]].spice_level - 1
                )
                if prefs["max_spice"] < 0:
                    raise Refusal(
                        "That dish already has the lowest spice level. Would you like another mild option?"
                    )
                wish.heat = "any"
            if "cheaper" in text:
                remaining = min(remaining, (swap["unit_price"] - 1) * qty)
        if remaining < qty:
            raise Refusal(
                "There’s no room left in this budget. Remove an item or change your limit first."
            )
        if kitchen:
            prefs["restaurant"] = kitchen
        if re.search(r"\b(?:lunch|dinner|meal)\b", text) and not wish.cuisine:
            prefs["meal"] = True
        filters = dict(
            cuisine=wish.cuisine or None,
            veg_only=wish.veg,
            max_price=remaining // qty,
            max_eta_minutes=wish.minutes,
            min_spice=4 if wish.heat == "spicy" else 0,
        )
        found = await self.call("search_restaurants", preferences=prefs, **filters)
        if similar and prefs["dish"] and not found["matches"]:
            found = await self.call(
                "search_restaurants", preferences={**prefs, "dish": ""}, **filters
            )
        matches = found["matches"]
        if not matches:
            self.state.choices = []
            if not (swap or kitchen) and await self.alternatives(wish, prefs, filters):
                return
            if self.state.hinglish:
                self.say(
                    "Aapki limits ke andar koi match nahi mila. Koi aur dish try karein?"
                )
            elif similar:
                self.say(
                    f"I couldn’t find a suitable {wish.cuisine} swap. Your cart is unchanged. Which other cuisine would you like?"
                )
            elif prefs.get("restaurant"):
                self.say(
                    "I can’t find an eligible match at that kitchen in your city. Should I check other kitchens?"
                )
            elif qty > 1:
                self.say(
                    f"No match for {qty} portions in {self.profile.city} within ₹{remaining} (₹{remaining // qty} each). Would you like a different dish?"
                )
            elif wish.cuisine:
                self.say(
                    f"I can’t find eligible {wish.cuisine} options in {self.profile.city} within ₹{remaining}. Would you like another cuisine?"
                )
            elif self.profile.allergens or wish.avoid:
                excluded = sorted(set(self.profile.allergens + wish.avoid))
                self.say(
                    "No match after checking your filters and excluding "
                    + ", ".join(excluded).replace("_", " ")
                    + ". Would you like to try another dish?"
                )
            else:
                self.say(
                    "No matching dishes with these filters. Your cart hasn’t changed. Want to try a different cuisine or budget?"
                )
            return
        first = matches[0]["dishes"][0]
        if swap or re.match(
            r"^(?:please )?(?:order|get me|add|bring me|i['’]ll take)\b", text
        ):
            await self.edit(cart, first["id"], qty, swap["dish_id"] if swap else None)
            return
        self.show(matches)
        if qty > 1:
            self.say(
                self.local(
                    f"{qty} × {first['name']} at ₹{first['price']} each comes to ₹{qty * first['price']}. Estimated delivery in {first['eta_minutes']} minutes.",
                    f"{first['name']} ki {qty} portions ka total ₹{qty * first['price']} hai. Lagbhag {first['eta_minutes']} minute lagenge.",
                )
            )
            return
        if self.state.hinglish:
            self.say(f"{first['name']} try kijiye. ")
            self.say(
                f"₹{first['price']} mein lagbhag {first['eta_minutes']} minute lagenge."
            )
            return
        if direct and self.language.model:
            self.emit("model", self.language.model)
        if ai or (direct and self.language.model):
            streamed = False
            try:
                async with asyncio.timeout(15):
                    async for token in self.language.recommend(self.state.choices):
                        self.say(token)
                        streamed = True
            except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError):
                if streamed:
                    self.say(" …")
                    self.emit("model", "Quick search · rules")
            if streamed:
                return
            self.emit("model", "Quick search · rules")
        self.say(
            f"Try {first['name']} for ₹{first['price']}. Estimated delivery in {first['eta_minutes']} minutes."
        )

    async def alternatives(self, wish, prefs, filters):
        """Broaden only the food choice. Never put a substitute in the cart."""
        if wish.dish and " " in wish.dish:
            keyword = wish.dish.split()[0]
        elif wish.cuisine and not wish.dish and wish.cuisine != "Desserts":
            keyword = ""
        else:
            return False
        found = await self.call(
            "search_restaurants",
            preferences={**prefs, "dish": keyword, "meal": True},
            **{**filters, "cuisine": None},
        )
        if not found["matches"]:
            return False
        self.emit("alternative", True)
        label = wish.dish or wish.cuisine
        self.say(
            self.local(
                f"No match for {label} with your filters in {self.profile.city}. Here are alternatives for {wish.quantity} within ₹{filters['max_price'] * wish.quantity}. Pick one to review.",
                f"{label} ka match nahi mila. Yeh doosre options hain. Preview ke liye ek chuniye.",
            )
        )
        self.show(found["matches"][:3])
        return True

    async def menu(self, rid, cart):
        data = await self.call("get_menu", restaurant_id=rid)
        wish = self.state.wish
        for match in data["matches"]:
            options = []
            for d in match["dishes"]:
                if wish.budget and d["price"] + cart["total"] > wish.budget:
                    continue
                try:
                    self.validate({d["id"]: 1})
                except Refusal:
                    continue
                options.append(d)
            match["dishes"] = options
        self.show(data["matches"])
        self.say(
            "Here’s the kitchen’s menu within your remaining limits."
            if self.state.choices
            else "No more dishes fit your current limits."
        )

    async def usual(self, cart, add):
        self.state.choices = []
        for pick in await self.history():
            dish = self.catalog.dishes[pick["id"]]
            available = {line["dish_id"]: line["quantity"] for line in cart["items"]}
            available[dish.id] = available.get(dish.id, 0) + 1
            try:
                self.validate(available)
            except Refusal:
                continue
            menu = await self.call("get_menu", restaurant_id=dish.restaurant_id)
            item = next(
                (d for m in menu["matches"] for d in m["dishes"] if d["id"] == dish.id),
                None,
            )
            if not item:
                continue
            if add:
                await self.edit(cart, dish.id, 1)
            else:
                self.state.wish.quantity = 1
                self.show(
                    [{"restaurant": menu["matches"][0]["restaurant"], "dishes": [item]}]
                )
                self.say(
                    self.local(
                        f"Your usual from {pick['restaurant']} is {dish.name} at ₹{dish.price}. Say “add it” to review one.",
                        f"Aapka usual {pick['restaurant']} se {dish.name} hai, ₹{dish.price} mein. Preview ke liye “pehla wala add karo” boliye.",
                    )
                )
            return
        self.say(
            self.local(
                "No past delivery fits your current cart and preferences. What would you like to try?",
                "Abhi koi purana order match nahi hua. Kya try karna hai?",
            )
        )

    async def turn(self, message: str, ticket: str | None, language="auto"):
        text, mixed = normalize(message)
        s = self.state
        pending, s.approval = s.approval, None
        s.hinglish = language == "hi" or (language == "auto" and (mixed or s.hinglish))
        self.emit("language", "hi" if s.hinglish else "en")
        if confirms(message):
            await self.confirm(pending, ticket)
            return
        if text in {"no", "no thanks", "stop", "nevermind", "never mind", "nahi"}:
            self.say(
                self.local(
                    "No order placed. You can keep editing your cart.",
                    "Order place nahi hua. Cart abhi edit kar sakte hain.",
                )
            )
            return
        if reason := unsafe_request(text):
            self.emit("model", "Safety rules")
            s.choices = []
            if reason == "negated":
                self.say(
                    self.local(
                        "I haven’t changed your cart or order.",
                        "Cart aur order mein koi change nahi hua.",
                    )
                )
                return
            if reason == "override":
                raise Refusal(
                    self.local(
                        "I can’t bypass your ordering checks. Please describe the food you want.",
                        "Safety checks skip nahi kar sakta. Aapko kya khana hai?",
                    )
                )
            raise Refusal(
                self.local(
                    "I can’t verify that restriction from the catalogue. I haven’t changed your cart.",
                    "Yeh restriction menu se verify nahi kar sakta. Cart mein koi change nahi hua.",
                )
            )
        if text in {
            "preview",
            "checkout",
            "review",
            "review order",
            "place order",
            "place my order",
            "order now",
            "check out",
        }:
            await self.review()
            return
        if text in {
            "track",
            "track order",
            "track my order",
            "order status",
            "where is my order",
            "where's my order",
            "cancel order",
            "cancel my order",
        }:
            if not s.order_id:
                raise Refusal(
                    self.local(
                        "You don’t have an order to track yet.",
                        "Abhi track karne ke liye koi order nahi hai.",
                    )
                )
            receipt = await self.call(
                "cancel_order" if text.startswith("cancel") else "track_order",
                order_id=s.order_id,
            )
            self.emit("order", receipt)
            status = receipt["status"].lower().replace("_", " ")
            self.say(
                self.local(
                    f"Your order is {status}.", f"Aapke order ka status {status} hai."
                )
            )
            return
        if re.fullmatch(
            r"(?:get me |order )?(?:something (?:nice|good|tasty)|anything|i(?:'m| am) hungry)",
            text,
        ):
            s.choices = []
            self.emit("model", "Direct search · rules")
            self.say(
                self.local(
                    "What sounds good right now — something spicy, a light meal, or dessert?",
                    "Aapko kya pasand hai — kuch teekha, halka ya meetha?",
                )
            )
            return
        excluded = set(self.profile.allergens + self.restrictions().avoid)
        if conflict := conflict_in_request(text, excluded):
            s.choices = []
            self.emit("model", "Safety rules")
            label = conflict.replace("_", " ")
            self.say(
                self.local(
                    f"I can’t offer that dish with your {label} exclusion. Try “show me dishes without {label}”.",
                    f"{label} ki wajah se yeh dish nahi de sakta. Koi aur dish try karein?",
                )
            )
            return
        cart = await self.call("view_cart")
        if text in {
            "my usual",
            "show my usual",
            "what's my usual",
            "what is my usual",
            "my regular",
            "order my usual",
            "add my usual",
            "reorder my usual",
            "the usual",
        }:
            await self.usual(cart, text.startswith(("order ", "add ", "reorder ")))
            return
        if re.search(r"\b(?:usual|regular order)\b", text):
            self.say(
                self.local(
                    "Set your filters first, then say “show my usual” to check past deliveries.",
                    "Pehle filters bataiye, phir “mera usual” boliye.",
                )
            )
            return
        if text in {
            "my cart",
            "show cart",
            "cart",
            "view cart",
            "show my cart",
            "what's in my cart",
        }:
            self.say(
                self.local(
                    f"Your cart total is ₹{cart['total']}. You have ₹{cart['budget'] - cart['total']} left in your profile budget.",
                    f"Cart ka total ₹{cart['total']} hai. Budget mein ₹{cart['budget'] - cart['total']} bache hain.",
                )
            )
            return
        if match := re.fullmatch(r"(add|set|remove) (d\d{4})(?: (\d{1,3}))?", text):
            action, did, q = match.groups()
            did = did.upper()
            await self.edit(
                cart,
                did,
                int(q or 1),
                did if action == "set" else None,
                action == "remove",
            )
            return
        if text.startswith("remove "):
            line = self.target(cart, text)
            await self.edit(cart, line["dish_id"], 1, remove=True)
            return
        if match := re.fullmatch(r"(?:show )?menu (r\d{3})", text):
            await self.menu(match[1].upper(), cart)
            return
        if text in {"show menu", "show the menu", "menu", "show me the menu"}:
            ids = {c["restaurant_id"] for c in s.choices}
            rid = cart["restaurant_id"] or (ids.pop() if len(ids) == 1 else None)
            if not rid:
                raise Refusal(
                    "Which kitchen’s menu should I open? Select its name in the results."
                )
            await self.menu(rid, cart)
            return
        if match := re.fullmatch(
            r"(?:add|order|choose|i want|i['’]ll take|go with|take|pick)?\s*(?:the )?(?:option )?(first|second|third|fourth|fifth|[1-5]|that|it)(?: one)?(?: please)?",
            text,
        ):
            pos = {
                "first": 1,
                "second": 2,
                "third": 3,
                "fourth": 4,
                "fifth": 5,
                "that": 1,
                "it": 1,
            }
            i = pos.get(match[1]) or int(match[1])
            if i > len(s.choices) or match[1] in ("it", "that") and len(s.choices) > 1:
                raise Refusal(
                    "Which dish do you mean? Pick a dish by name or select it on the menu."
                )
            await self.edit(cart, s.choices[i - 1]["id"], s.wish.quantity)
            return
        if match := re.fullmatch(
            rf"(?:make|change|set) (?:it|that|the quantity) (?:to )?({NUMBER})(?: please)?",
            text,
        ):
            line = self.target(cart, text)
            await self.edit(cart, line["dish_id"], count(match[1]), line["dish_id"])
            return
        if text.startswith(("swap ", "replace ", "switch ")) or text in (
            "less spicy",
            "make it less spicy",
        ):
            line = self.target(cart, text.split(" for ")[0])
            request = re.split(r"\s(?:for|with|to)\s", text, maxsplit=1)[-1]
            if request == text and "less spicy" not in text:
                raise Refusal("What would you like instead?")
            await self.search(request, cart, line)
            return
        await self.search(text, cart)
