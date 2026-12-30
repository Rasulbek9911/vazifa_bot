from django.core.management.base import BaseCommand

from book_shop.models import Region, District

# mukammal-bot-paid/handlers/users/user_registration.py dagi REGIONS ro'yxati bilan bir xil
# (ikkala botda ham bir xil viloyat/tuman nomlari ishlatilishi uchun)
REGIONS = {
    "Toshkent shahri": [
        "Bektemir", "Chilonzor", "Mirobod", "Mirzo Ulug'bek",
        "Sergeli", "Shayxontohur", "Olmazor", "Uchtepa", "Yakkasaroy",
        "Yangihayot", "Yunusobod", "Yashnobod",
    ],
    "Toshkent viloyati": [
        "Angren", "Bekobod", "Bo'ka", "Bo'stonliq", "Chirchiq", "Chinoz",
        "Qibray", "Ohangaron", "Oqqo'rg'on", "Parkent", "Piskent", "Quyichirchiq",
        "Toshkent tumani", "Urtachirchiq", "Yuqorichirchiq", "Zangiota", "Yangiyul",
    ],
    "Samarqand viloyati": [
        "Samarqand shahri", "Samarqand tumani", "Bulung'ur", "Ishtixon", "Jomboy", "Kattaqo'rg'on",
        "Narpay", "Nurobod", "Oqdaryo", "Paxtachi", "Pastdarg'om", "Payariq",
        "Qo'shrabot", "Toyloq", "Urgut",
    ],
    "Buxoro viloyati": [
        "Buxoro shahri", "Buxoro tumani", "Vobkent", "G'ijduvon", "Jondor", "Kogon",
        "Olot", "Peshku", "Qorovulbozor", "Romitan", "Shofirkon",
        "Qorako'l",
    ],
    "Farg'ona viloyati": [
        "Farg'ona shahri", "Farg'ona tumani", "Oltiariq", "Bag'dod", "Beshariq", "Buvayda",
        "Dang'ara", "Furqat", "Qo'qon", "Marg'ilon", "Quva",
        "Qo'shtepa", "Rishton", "So'x", "Toshloq", "Uchko'prik", "O'zbekiston",
        "Yozyovon",
    ],
    "Andijon viloyati": [
        "Andijon shahri", "Andijon tumani", "Asaka", "Baliqchi", "Bo'ston", "Buloqboshi",
        "Jalaquduq", "Izboskan", "Qo'rg'ontepa", "Marhamat", "Oltinkol",
        "Paxtaobod", "Shahrixon", "Ulug'nor", "Xo'jaobod",
    ],
    "Namangan viloyati": [
        "Namangan shahri", "Namangan tumani", "Chortoq", "Chust", "Davlatobod",
        "Kosonsoy", "Mingbuloq", "Norin", "Pop", "To'raqo'rg'on",
        "Uchqo'rg'on", "Uychi", "Yangi Namangan", "Yangiqo'rg'on",
    ],
    "Qashqadaryo viloyati": [
        "Qarshi shahri", "Qarshi tumani", "Chiroqchi", "Dehqonobod", "G'uzor",
        "Kasbi", "Kitob", "Ko'kdala", "Koson", "Mirishkor",
        "Muborak", "Nishon", "Qamashi", "Shahrisabz", "Yakkabog'",
    ],
    "Surxondaryo viloyati": [
        "Termiz shahri", "Termiz tumani", "Angor", "Bandixon", "Boysun", "Denov",
        "Jarqo'rg'on", "Muzrabot", "Oltinsoy", "Qiziriq", "Qumqo'rg'on",
        "Sariosiyo", "Sherobod", "Sho'rchi", "Uzun",
    ],
    "Xorazm viloyati": [
        "Urganch shahri", "Urganch tumani", "Bog'ot", "Gurlan", "Xiva", "Xonqa",
        "Hazorasp", "Qo'shko'pir", "Shovot", "Tuproqqal'a", "Yangiariq",
        "Yangibozor",
    ],
    "Jizzax viloyati": [
        "Jizzax shahri", "Arnasoy", "Baxmal", "Do'stlik", "Forish",
        "G'allaorol", "Mirzacho'l", "Paxtakor", "Sharof Rashidov",
        "Yangiobod", "Zafarobod", "Zarbdor", "Zomin",
    ],
    "Sirdaryo viloyati": [
        "Guliston shahri", "Guliston tumani", "Sirdaryo tumani", "Baxt", "Boyovut", "Havast", "Mirzaobod",
        "Oqoltin", "Sardoba", "Sayxunobod", "Shirin", "Xovos",
    ],
    "Navoiy viloyati": [
        "Navoiy shahri", "Karmana", "Konimex", "Navbahor", "Nurota",
        "Qiziltepa", "Tomdi", "Uchquduq", "Xatirchi",
    ],
    "Qoraqalpog'iston": [
        "Nukus shahri", "Amudaryo", "Beruniy", "Chimboy", "Ellikkala",
        "Kegeyli", "Mo'ynoq", "Nukus tumani", "Qanliko'l", "Qo'ng'irot",
        "Qorao'zak", "Shumanay", "Taxiatosh", "Taxtako'pir", "To'rtko'l", "Xo'jayli",
    ],
}


class Command(BaseCommand):
    help = "Viloyat va tumanlarni REGIONS ro'yxati asosida DB'ga yuklaydi (idempotent)"

    def handle(self, *args, **options):
        created_regions = 0
        created_districts = 0

        for region_name, districts in REGIONS.items():
            region, was_created = Region.objects.get_or_create(name=region_name)
            if was_created:
                created_regions += 1

            for district_name in districts:
                _, was_created = District.objects.get_or_create(region=region, name=district_name)
                if was_created:
                    created_districts += 1

        self.stdout.write(self.style.SUCCESS(
            f"Tayyor: {created_regions} ta yangi viloyat, {created_districts} ta yangi tuman qo'shildi."
        ))
