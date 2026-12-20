// `context` was prose before the collector started emitting caption/URL pairs.
// Never turn arbitrary text in an imported post into a trusted source link.
const sources: Record<string, RegExp> = {
  特朗普旧帖: /^https:\/\/truthsocial\.com\/@realDonaldTrump\/\d+$/,
  特朗普此前自转: /^https:\/\/truthsocial\.com\/@realDonaldTrump\/\d+$/,
  美联储:
    /^https:\/\/www\.federalreserve\.gov\/newsevents\/pressreleases\/monetary\d{8}a\.htm$/,
  联合国新闻:
    /^https:\/\/news\.un\.org\/(?:feed\/view\/)?en\/story\/\d{4}\/\d{2}\/\d+$/,
  "PBS News Hour": /^https:\/\/www\.pbs\.org\/newshour\/[a-z-]+\/[a-z0-9-]+$/,
  美国联邦公报:
    /^https:\/\/www\.federalregister\.gov\/documents\/\d{4}\/\d{2}\/\d{2}\/\d{4}-\d+\/[a-z0-9-]+$/,
  英国政府: /^https:\/\/www\.gov\.uk\/government\/news\/[a-z0-9-]+$/,
}

export function truthContext(context?: string | null) {
  const lines = (context ?? "").trim().split(/\r?\n/)
  const citations: {
    origin: string
    date: string
    title: string
    url: string
  }[] = []
  const prose: string[] = []
  for (let i = 0; i < lines.length; i++) {
    const caption = lines[i].match(
      /^(.+?) · (\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2} 北京时间| 刊登)) · (.+)$/
    )
    const url = lines[i + 1]
    if (
      caption &&
      url &&
      Object.hasOwn(sources, caption[1]) &&
      (caption[1] === "美国联邦公报") === caption[2].endsWith(" 刊登") &&
      sources[caption[1]].test(url)
    ) {
      const [, origin, date, title] = caption
      citations.push({ origin, date, title, url })
      i++
    } else {
      prose.push(lines[i])
    }
  }
  return { background: prose.join("\n").trim(), citations }
}
