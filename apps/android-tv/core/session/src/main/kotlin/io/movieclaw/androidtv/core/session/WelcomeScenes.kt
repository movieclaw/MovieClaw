package io.movieclaw.androidtv.core.session

import io.movieclaw.core.i18n.AppLocale

/**
 * 欢迎页轮播的一句台词（对齐 Apple 端 `Shared/Welcome/WelcomeQuotes.json`）：影史经典电影原句，
 * 中文界面展示中文台词（外语片附原句）与「《片名》年份」，西文界面展示原句/英文译文与「Film · Year」。
 */
data class WelcomeScene(
    val id: Int,
    private val zhLine: String,
    private val rawOriginal: String?,
    private val englishLine: String?,
    private val zhFilm: String,
    private val enFilm: String,
    val year: Int,
) {
    val line: String
        get() = if (AppLocale.current == AppLocale.ZH_HANS) zhLine else (rawOriginal ?: englishLine ?: zhLine)

    val original: String?
        get() = if (AppLocale.current == AppLocale.ZH_HANS) rawOriginal else null

    val film: String
        get() = if (AppLocale.current == AppLocale.ZH_HANS) zhFilm else enFilm

    val credit: String
        get() = if (AppLocale.current == AppLocale.ZH_HANS) "《$zhFilm》$year" else "$enFilm · $year" // i18n-ignore

    companion object {
        val all: List<WelcomeScene> by lazy {
            quotes.mapIndexed { i, q -> WelcomeScene(i, q.zhLine, q.original, q.english, q.zhFilm, q.enFilm, q.year) }
        }

        /** 第 [index] 句（轮播一直加一，转回开头） */
        fun at(scenes: List<WelcomeScene>, index: Int): WelcomeScene? =
            if (scenes.isEmpty()) null else scenes[Math.floorMod(index, scenes.size)]
    }
}

private class Q(
    val zhLine: String,
    val original: String?,
    val english: String?,
    val zhFilm: String,
    val enFilm: String,
    val year: Int,
)

private val quotes = listOf(
    Q("毕竟，明天又是新的一天。", "After all, tomorrow is another day.", null, "乱世佳人", "Gone with the Wind", 1939), // i18n-ignore
    Q("我会给他一个无法拒绝的条件。", "I'm gonna make him an offer he can't refuse.", null, "教父", "The Godfather", 1972), // i18n-ignore
    Q("我本来可以出人头地的。", "I coulda been a contender.", null, "码头风云", "On the Waterfront", 1954), // i18n-ignore
    Q("没有什么地方比得上家。", "There's no place like home.", null, "绿野仙踪", "The Wizard of Oz", 1939), // i18n-ignore
    Q("我们永远拥有巴黎。", "We'll always have Paris.", null, "卡萨布兰卡", "Casablanca", 1942), // i18n-ignore
    Q("好了，德米尔先生，\n我准备好拍特写了。", "All right, Mr. DeMille,\nI'm ready for my close-up.", null, "日落大道", "Sunset Boulevard", 1950), // i18n-ignore
    Q("愿原力与你同在。", "May the Force be with you.", null, "星球大战", "Star Wars", 1977), // i18n-ignore
    Q("系好安全带，\n今晚会是个颠簸的夜晚。", "Fasten your seatbelts.\nIt's going to be a bumpy night.", null, "彗星美人", "All About Eve", 1950), // i18n-ignore
    Q("你在跟我说话吗？", "You talkin' to me?", null, "出租车司机", "Taxi Driver", 1976), // i18n-ignore
    Q("爱就是永远不必说抱歉。", "Love means never having to say you're sorry.", null, "爱情故事", "Love Story", 1970), // i18n-ignore
    Q("那是构成梦的材料。", "The stuff that dreams are made of.", null, "马耳他之鹰", "The Maltese Falcon", 1941), // i18n-ignore
    Q("E.T. 打电话回家。", "E.T. phone home.", null, "E.T. 外星人", "E.T. the Extra-Terrestrial", 1982), // i18n-ignore
    Q("是美女杀死了野兽。", "It was Beauty killed the Beast.", null, "金刚", "King Kong", 1933), // i18n-ignore
    Q("我是邦德，詹姆斯·邦德。", "Bond. James Bond.", null, "诺博士", "Dr. No", 1962), // i18n-ignore
    Q("你需要一条更大的船。", "You're gonna need a bigger boat.", null, "大白鲨", "Jaws", 1975), // i18n-ignore
    Q("我会回来的。", "I'll be back.", null, "终结者", "The Terminator", 1984), // i18n-ignore
    Q("妈妈说，人生就像一盒巧克力，\n你永远不知道下一块是什么味道。", "My mama always said life was like a box of chocolates.\nYou never know what you're gonna get.", null, "阿甘正传", "Forrest Gump", 1994), // i18n-ignore
    Q("你一开口，我就被你打动了。", "You had me at hello.", null, "甜心先生", "Jerry Maguire", 1996), // i18n-ignore
    Q("你把它建起来，他就会来。", "If you build it, he will come.", null, "梦幻之地", "Field of Dreams", 1989), // i18n-ignore
    Q("嗯，人无完人。", "Well, nobody's perfect.", null, "热情如火", "Some Like It Hot", 1959), // i18n-ignore
    Q("玫瑰花蕾。", "Rosebud.", null, "公民凯恩", "Citizen Kane", 1941), // i18n-ignore
    Q("我们有时都会有点疯狂。", "We all go a little mad sometimes.", null, "惊魂记", "Psycho", 1960), // i18n-ignore
    Q("亲近你的朋友，\n更要亲近你的敌人。", "Keep your friends close,\nbut your enemies closer.", null, "教父 2", "The Godfather Part II", 1974), // i18n-ignore
    Q("休斯顿，我们遇到麻烦了。", "Houston, we have a problem.", null, "阿波罗 13 号", "Apollo 13", 1995), // i18n-ignore
    Q("你跳，我也跳。", "You jump, I jump.", null, "泰坦尼克号", "Titanic", 1997), // i18n-ignore
    Q("希望是美好的，也许是人间至善，\n而美好的事物永不消逝。", "Hope is a good thing, maybe the best of things,\nand no good thing ever dies.", null, "肖申克的救赎", "The Shawshank Redemption", 1994), // i18n-ignore
    Q("抓住今天，孩子们，\n让你们的生命超凡脱俗。", "Carpe diem. Seize the day, boys.\nMake your lives extraordinary.", null, "死亡诗社", "Dead Poets Society", 1989), // i18n-ignore
    Q("不管你将来做什么，都要爱它，\n就像你小时候爱放映室那样。", "Whatever you end up doing, love it.", null, "天堂电影院", "Cinema Paradiso", 1988), // i18n-ignore
    Q("陆地？对我来说，\n陆地是一艘太大的船。", "Land? Land is a ship too big for me.", null, "海上钢琴师", "The Legend of 1900", 1998), // i18n-ignore
    Q("人生总是这么痛苦吗？\n还是只有小时候是这样？\n——总是如此。", "Is life always this hard,\nor is it just when you're a kid?\nAlways like this.", null, "这个杀手不太冷", "Léon: The Professional", 1994), // i18n-ignore
    Q("这不是你的错。", "It's not your fault.", null, "心灵捕手", "Good Will Hunting", 1997), // i18n-ignore
    Q("假如再也见不到你，\n祝你早安、午安、晚安。", "In case I don't see ya,\ngood afternoon, good evening, and good night!", null, "楚门的世界", "The Truman Show", 1998), // i18n-ignore
    Q("罗马！无论如何，是罗马。", "Rome! By all means, Rome.", null, "罗马假日", "Roman Holiday", 1953), // i18n-ignore
    Q("如果你跳错了，缠在一起了，\n那就继续跳下去。", "If you make a mistake, get all tangled up,\njust tango on.", null, "闻香识女人", "Scent of a Woman", 1992), // i18n-ignore
    Q("早安，公主！", "Buongiorno, principessa!", null, "美丽人生", "Life Is Beautiful", 1997), // i18n-ignore
    Q("救一人，即救全世界。", "Whoever saves one life saves the world entire.", null, "辛德勒的名单", "Schindler's List", 1993), // i18n-ignore
    Q("他们可以夺走我们的生命，\n但永远夺不走我们的自由！", "They may take our lives,\nbut they'll never take our freedom!", null, "勇敢的心", "Braveheart", 1995), // i18n-ignore
    Q("我们生前的所作所为，\n将在永恒中回响。", "What we do in life echoes in eternity.", null, "角斗士", "Gladiator", 2000), // i18n-ignore
    Q("我们唯一能决定的，\n是如何利用被赋予的时间。", "All we have to decide is what to do\nwith the time that is given to us.", null, "指环王：护戒使者", "The Lord of the Rings: The Fellowship of the Ring", 2001), // i18n-ignore
    Q("根本没有勺子。", "There is no spoon.", null, "黑客帝国", "The Matrix", 1999), // i18n-ignore
    Q("路？我们要去的地方，不需要路。", "Roads? Where we're going, we don't need roads.", null, "回到未来", "Back to the Future", 1985), // i18n-ignore
    Q("如果你有梦想，就要守护它。", "You got a dream, you gotta protect it.", null, "当幸福来敲门", "The Pursuit of Happyness", 2006), // i18n-ignore
    Q("记住你是谁。", "Remember who you are.", null, "狮子王", "The Lion King", 1994), // i18n-ignore
    Q("飞向宇宙，浩瀚无垠！", "To infinity and beyond!", null, "玩具总动员", "Toy Story", 1995), // i18n-ignore
    Q("冒险就在那里！", "Adventure is out there!", null, "飞屋环游记", "Up", 2009), // i18n-ignore
    Q("为什么这么严肃？", "Why so serious?", null, "蝙蝠侠：黑暗骑士", "The Dark Knight", 2008), // i18n-ignore
    Q("别害怕把梦做得更大一点，亲爱的。", "You mustn't be afraid to dream\na little bigger, darling.", null, "盗梦空间", "Inception", 2010), // i18n-ignore
    Q("能力越大，责任越大。", "With great power comes great responsibility.", null, "蜘蛛侠", "Spider-Man", 2002), // i18n-ignore
    Q("沉湎于梦想而忘记生活，\n是没有好处的。", "It does not do to dwell on dreams\nand forget to live.", null, "哈利·波特与魔法石", "Harry Potter and the Sorcerer's Stone", 2001), // i18n-ignore
    Q("敬那些做梦的人，\n哪怕他们看起来有点傻。", "Here's to the ones who dream,\nfoolish as they may seem.", null, "爱乐之城", "La La Land", 2016), // i18n-ignore
    Q("曾经发生过的事情不可能忘记，\n只不过是想不起来而已。", null, "Nothing that happens is ever forgotten,\neven if you can't remember it.", "千与千寻", "Spirited Away", 2001), // i18n-ignore
    Q("我们曾经仰望星空，\n思考自己在星辰间的位置。", "We used to look up at the sky and wonder\nat our place in the stars.", null, "星际穿越", "Interstellar", 2014), // i18n-ignore
    Q("不要温和地走进那个良夜。", "Do not go gentle into that good night.", null, "星际穿越", "Interstellar", 2014), // i18n-ignore
    Q("所有这些时刻，终将消逝在时光中，\n一如雨中的泪水。", "All those moments will be lost in time,\nlike tears in rain.", null, "银翼杀手", "Blade Runner", 1982), // i18n-ignore
    Q("抱歉，戴夫，恐怕我做不到。", "I'm sorry, Dave. I'm afraid I can't do that.", null, "2001太空漫游", "2001: A Space Odyssey", 1968), // i18n-ignore
    Q("如果宇宙中只有我们，\n那真是太浪费空间了。", "If it's just us,\nit seems like an awful waste of space.", null, "超时空接触", "Contact", 1997), // i18n-ignore
    Q("如果你能从头到尾看清自己的一生，\n你会改变什么吗？", "If you could see your whole life from start to finish,\nwould you change things?", null, "降临", "Arrival", 2016), // i18n-ignore
    Q("念念不忘，必有回响。", null, "What you never forget\nwill always echo back.", "一代宗师", "The Grandmaster", 2013), // i18n-ignore
    Q("如果记忆也是一个罐头的话，\n我希望这一个罐头不会过期。", null, "If memories could be canned,\nI hope this can would never expire.", "重庆森林", "Chungking Express", 1994), // i18n-ignore
    Q("说的是一辈子！差一年、一个月、\n一天、一个时辰，都不算一辈子！", null, "I mean a lifetime! Not a year, a month,\na day or even an hour less!", "霸王别姬", "Farewell My Concubine", 1993), // i18n-ignore
    Q("这世界上有一种鸟是没有脚的，\n它只可以一直飞呀飞，\n飞累了就在风里面睡觉。", null, "There's a kind of bird without legs.\nIt can only fly and fly,\nand when it's tired it sleeps in the wind.", "阿飞正传", "Days of Being Wild", 1990), // i18n-ignore
    Q("那个时代已过去，\n属于那个时代的一切，都不存在了。", null, "That era has passed.\nNothing that belonged to it exists anymore.", "花样年华", "In the Mood for Love", 2000), // i18n-ignore
    Q("当你不能够再拥有的时候，\n你唯一可以做的，就是令自己不要忘记。", null, "When you can no longer have something,\nthe only thing you can do is not forget.", "东邪西毒", "Ashes of Time", 1994), // i18n-ignore
    Q("对不起，我是警察。", null, "Sorry, I'm a cop.", "无间道", "Infernal Affairs", 2002), // i18n-ignore
    Q("如果非要在这份爱上加一个期限，\n我希望是……一万年。", null, "If I must put a time limit on this love,\nI hope it is… ten thousand years.", "大话西游之大圣娶亲", "A Chinese Odyssey Part Two: Cinderella", 1995), // i18n-ignore
    Q("让子弹飞一会儿。", null, "Let the bullets fly a while.", "让子弹飞", "Let the Bullets Fly", 2010), // i18n-ignore
    Q("把手握紧，里面什么也没有；\n把手松开，你拥有的是一切。", null, "Clench your fist and there's nothing in it.\nOpen your hand and you hold everything.", "卧虎藏龙", "Crouching Tiger, Hidden Dragon", 2000), // i18n-ignore
    Q("不管最终结果将人类历史导向何处，\n我们决定，选择希望。", null, "Wherever this leads human history,\nwe have chosen hope.", "流浪地球", "The Wandering Earth", 2019), // i18n-ignore
)
