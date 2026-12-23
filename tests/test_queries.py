"""Phase 4 personal history and published catalog queries over TCP."""
import subprocess
import time

from integration import ROOT, Server, response
from test_phase2 import AuctionFixture, PASSWORD


class QueryTests(AuctionFixture):
    def test_search_by_text_and_half_open_time_window(self):
        owner, guest = self.peer("owner"), self.peer("guest")
        self.room(owner, publish=False)
        self.assertEqual(owner.ok("ITEM_SEARCH")["items"], [])
        room = owner.ok("ROOM_CREATE", name="Máy ảnh", description="")["id"]
        start = int(time.time()) + 3600
        first = self.item(owner, room, "Ống kính 50mm", description="Độ mới 90%_",
                          planned_start_at=start)
        second = self.item(owner, room, "Chân máy", planned_start_at=start+60)
        owner.ok("ROOM_PUBLISH", room_id=room)

        def ids(**filters):
            return [i["id"] for i in guest.ok("ITEM_SEARCH", **filters)["items"]]

        self.assertEqual(ids(), [first, second])
        self.assertEqual(ids(query="ống KÍNH"), [first])
        self.assertEqual(ids(query="độ MỚI"), [first])
        self.assertEqual(ids(query="%_"), [first])
        self.assertEqual(ids(query="mất"), [])
        self.assertEqual(ids(from_at=start, to_at=start+60), [first])
        self.assertEqual(ids(from_at=start+60), [second])
        self.assertEqual(ids(query="máy", to_at=start+60), [])
        result = guest.ok("ITEM_SEARCH", query="chân")["items"][0]
        self.assertEqual(result["room_name"], "Máy ảnh")
        self.assertEqual(result["status"], "QUEUED")
        self.assertEqual(guest.ok("HISTORY_GET")["history"], [])
        another, _ = self.room(owner)
        guest.ok("ROOM_JOIN", room_id=another)
        guest.ok("ITEM_SEARCH", query="ống")
        self.denied(guest, "ROOM_JOIN", "ALREADY_IN_ROOM", room_id=result["room_id"])
        guest.ok("ROOM_LEAVE")
        guest.ok("ROOM_JOIN", room_id=result["room_id"])
        self.assertEqual(guest.ok("HISTORY_GET")["summary"]["total"], 0)

    def test_query_validation_and_authentication(self):
        guest = self.peer()
        for command in ("ITEM_SEARCH", "HISTORY_GET"):
            self.denied(guest, command, "AUTH_REQUIRED")
        guest.register_login("visitor")
        for fields in ({"offset": -1}, {"from_at": 20, "to_at": 20}, {"from_at": 20, "to_at": 10},
                       {"query": 1}, {"query": "a"*513}, {"query": None}, {"to_at": True},
                       {"from_at": "123"}, {"offset": None}):
            self.denied(guest, "ITEM_SEARCH", "INVALID_REQUEST", **fields)
        for fields in ({"item_id": 0}, {"offset": 1.5}, {"item_id": None}):
            self.denied(guest, "HISTORY_GET", "INVALID_REQUEST", **fields)
        self.assertEqual(guest.ok("HISTORY_GET")["summary"],
                         dict(total=0, live=0, won=0, lost=0, bought=0, viewed=0, bids=0))

    def test_search_and_purchase_history_pages(self):
        owner, buyer = self.peer("owner"), self.peer("buyer")
        room = owner.ok("ROOM_CREATE", name="Phòng", description="")["id"]
        items = [self.item(owner, room, f"Đồ {i}") for i in range(11)]
        owner.ok("ROOM_PUBLISH", room_id=room)
        page = buyer.ok("ITEM_SEARCH")
        self.assertEqual(len(page["items"]), 10)
        self.assertEqual(page["next_offset"], 10)
        last = buyer.ok("ITEM_SEARCH", offset=page["next_offset"])
        self.assertEqual([i["id"] for i in last["items"]], items[10:])
        self.assertIsNone(last["next_offset"])
        buyer.ok("ROOM_JOIN", room_id=room)
        for item in items:
            buyer.ok("BUY_NOW", item_id=item)
        current = buyer.ok("HISTORY_GET")
        self.assertEqual(current["summary"]["bought"], 11)
        self.assertEqual(current["summary"]["won"], 0)
        self.assertEqual(current["next_offset"], 10)
        other = buyer.ok("HISTORY_GET", offset=10)
        self.assertEqual(current["summary"], other["summary"])
        self.assertIsNone(other["next_offset"])
        self.assertEqual([v["item_id"] for v in current["history"]+other["history"]], items[::-1])
        self.assertEqual(owner.ok("HISTORY_GET", user_id=2)["summary"]["total"], 0)

    def test_live_loss_spectator_and_private_bids_after_restart(self):
        owner, bidder, buyer, viewer = [self.peer(n) for n in ("owner", "bidder", "buyer", "viewer")]
        room = owner.ok("ROOM_CREATE", name="Trực tiếp", description="")["id"]
        item = self.item(owner, room, planned_start_at=int(time.time())+2)
        owner.ok("ROOM_PUBLISH", room_id=room)
        bidder.ok("ROOM_JOIN", room_id=room)
        self.assertEqual(response(bidder.sock)["event"], "ITEM_STARTED")
        match = viewer.ok("ITEM_SEARCH")["items"][0]
        self.assertEqual(match["status"], "LIVE")
        viewer.ok("ROOM_JOIN", room_id=match["room_id"])
        buyer.ok("ROOM_JOIN", room_id=room)
        self.assertEqual(viewer.ok("HISTORY_GET")["summary"]["live"], 1)
        viewer.ok("ROOM_LEAVE")
        for i in range(11):
            bidder.ok("BID", item_id=item, amount_vnd=110000+i*10000)
        self.denied(bidder, "BID", "BID_TOO_LOW", item_id=item, amount_vnd=210001)
        buyer.ok("BUY_NOW", item_id=item)
        self.assertEqual(viewer.ok("HISTORY_GET")["history"][0]["outcome"], "VIEWED")
        self.assertEqual(buyer.ok("HISTORY_GET")["history"][0]["outcome"], "BOUGHT")
        self.assertEqual(buyer.ok("HISTORY_GET", user_id=2, item_id=item)["bids"], [])
        self.assertEqual(viewer.ok("ITEM_SEARCH")["items"][0]["status"], "SOLD")
        self.server.close()
        self.server = Server(self.directory.name)
        client = self.peer()
        client.ok("LOGIN", username="bidder", password=PASSWORD)
        result = client.ok("HISTORY_GET")
        self.assertEqual(result["summary"], dict(total=1,won=0,lost=1,bought=0,viewed=0,live=0,bids=11))
        self.assertEqual(result["history"][0]["my_highest_vnd"], 210000)
        self.assertEqual(result["history"][0]["final_price_vnd"], 500000)
        first = client.ok("HISTORY_GET", item_id=item)
        self.assertEqual(first["bids"][0]["amount_vnd"], 210000)
        last = client.ok("HISTORY_GET", item_id=item, offset=first["next_offset"])
        self.assertEqual(last["bids"][0]["amount_vnd"], 110000)
        self.assertIsNone(last["next_offset"])

    def test_menu_search_join_and_history(self):
        owner, guest = self.peer("owner"), self.peer("guest")
        guest.ok("LOGOUT")
        room, item = self.room(owner)
        start = time.strftime("%Y-%m-%d %H:%M:%S",time.localtime())
        commands = ["2","guest",PASSWORD,"17","ĐẤU GIÁ",start,"","1","16",str(item),"y",
                    "18","1","0"]
        run = subprocess.run([str(ROOT/"build/client"),"127.0.0.1",str(self.server.port)],
                             input="\n".join(commands)+"\n", text=True, capture_output=True, timeout=12)
        self.assertEqual(run.returncode, 0, run.stderr)
        for marker in ("[1] Phòng",f"tham gia phòng #{room}", "Đã tham gia: 1", "Mua ngay: 1",
                       "Các lần bạn đặt giá", "Không có kết quả."):
            self.assertIn(marker, run.stdout)
        self.assertNotIn("Thất bại", run.stdout)
