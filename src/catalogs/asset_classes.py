from functools import lru_cache

# Asset classes the user can exclude from spot analysis and the screener.
ASSET_CLASS_META = {
    "stablecoins": {"label": "Stablecoins", "description": "Fiat & crypto-backed pegs, FX stables, bridged stables, yield-bearing receipts"},
    "wrapped": {"label": "Wrapped assets", "description": "WBTC, WETH, WSOL and other wrapped major coins"},
    "liquid_staking": {"label": "Liquid staking / restaking", "description": "wstETH, weETH, rETH, cbETH and other LSD/LRT receipts"},
    "tokenized_stocks": {"label": "Tokenized stocks & ETFs", "description": "xStocks, bStocks, dStocks, Ondo and other equity tokens"},
    "tbill_rwa": {"label": "T-bills, funds & RWA", "description": "Tokenized treasuries, money-market funds, private credit, commodities"},
    "dead": {"label": "Dead / deprecated", "description": "Abandoned pegs and delisted tokens"},
}

ASSET_CLASS_KEYS = tuple(ASSET_CLASS_META)

# Symbols per class, stored uppercase.
_SYMBOLS_RAW = {
    "stablecoins": (
        'AEUR', 'ALUSD', 'APXUSD', 'APYUSD', 'AUDD', 'AUDF', 'AUDM', 'AUDX', 'AUSD', 'AUSDC',
        'AUSDT', 'AVUSD', 'AXLUSDC', 'BFUSD', 'BNBUSD', 'BNUSD', 'BOLD', 'BRL1', 'BRLA', 'BRLM',
        'BRLV', 'BRZ', 'BSC-USD', 'BTCUSD', 'BUCK', 'BVUSDC', 'CADC', 'CADD', 'CADM', 'CASH',
        'CGUSD', 'CHFAU', 'CHFM', 'CHUSD', 'CJPY', 'CKUSDC', 'CNGN', 'COPM', 'CRVUSD', 'CTUSD',
        'CUSD', 'CUSDC', 'CUSDO', 'CUSDT', 'DAI', 'DAI2', 'DFIUSD', 'DOLA', 'EARNUSD', 'EMXN',
        'ETH:GUSDCQ', 'ETH:GUSDTQ', 'ETHUSDC', 'EUR0', 'EURAU', 'EURC', 'EURCV', 'EURE', 'EURI',
        'EURM', 'EUROP', 'EUROT', 'EURQ', 'EURR', 'EURS', 'EURT', 'EUSD', 'EUSDT', 'FDUSD',
        'FIDD', 'FRAX', 'FRXUSD', 'FTUSD', 'FXSAVE', 'FXUSD', 'GBPE', 'GBPM', 'GGUSD', 'GHO',
        'GRAI', 'GUSD', 'GUSDCQ', 'GUSDTQ', 'GYEN', 'HAI', 'HBD', 'HCHF', 'HLUSD', 'HOLLAR',
        'HYUSD', 'IDRT', 'IDRX', 'INVUSD', 'IUSD', 'JEUR', 'JPYC', 'JPYM', 'JPYSC', 'JPYT',
        'JUPUSD', 'JUSD', 'JUSDC', 'KESM', 'KGST', 'KRW1', 'KRWO', 'KRWQ', 'KUSD', 'LISUSD',
        'LIUSD', 'LUSD', 'LVLUSD', 'LVUSD', 'MANTRAUSD', 'MCUSD', 'MIM', 'MIMATIC', 'MKUSD',
        'MONEY', 'MSUSD', 'MUSD', 'MUSDC', 'MXNE', 'NECT', 'NGNM', 'NTBILL', 'NUSD', 'NXUSD',
        'OTFY', 'OUSD', 'PATHUSD', 'PHPM', 'PMUSD', 'PUSD', 'PYUSD', 'QCAD', 'REUR', 'REUSD',
        'REUSDE', 'RLUSD', 'RLUST', 'RUSD', 'RZUSD', 'SATUSD', 'SBC', 'SBUSD', 'SBUSDT', 'SDAI',
        'SEUR', 'SFRAX', 'SFRXUSD', 'SIGUSD', 'SOFID', 'SPUSD', 'SRUSD', 'SSUPERUSD',
        'STEAKCUSDC', 'STUSD', 'SUIUSDE', 'SUSD', 'SUSDC', 'SUSDE', 'SUSDS', 'SVJUSD', 'TGBP',
        'THUSD', 'TRUSD', 'TRYB', 'TUSD', 'U', 'USAD', 'USAT', 'USC', 'USD+', 'USD0', 'USD1',
        'USD3', 'USDA', 'USDAI', 'USDAT', 'USDB', 'USDC', 'USDC.ARB', 'USDC.AVAX', 'USDC.E',
        'USDC.ETH', 'USDC.N', 'USDC.POL', 'USDC.SOL', 'USDC.SUI', 'USDCV', 'USDCX', 'USDD',
        'USDE', 'USDF', 'USDFC', 'USDG', 'USDGLO', 'USDGO', 'USDH', 'USDJ', 'USDKG', 'USDL',
        'USDM', 'USDM1', 'USDO', 'USDON', 'USDP', 'USDPT', 'USDQ', 'USDRIF', 'USDS', 'USDSM',
        'USDST', 'USDSUI', 'USDT', 'USDT+', 'USDT.Z', 'USDT0', 'USDTB', 'USDTZ', 'USDU', 'USDV',
        'USDW', 'USDXL', 'USDZ', 'USDZC', 'USN', 'USX', 'UUSD', 'UXD', 'VAI', 'VBUSDC', 'VCHF',
        'VCRED', 'VEUR', 'VGBP', 'VNST', 'VUSD', 'WAETHUSDC', 'WAETHUSDT', 'WAPLAUSDT0', 'WBRL',
        'WCOP', 'WDAI', 'WFRAX', 'WITRY', 'WMXN', 'WNUSDT0', 'WPEN', 'WSRUSD', 'WUSD',
        'WUSDC.B', 'XDAI', 'XMD', 'XSGD', 'XTUSD', 'XUSD', 'XUSDC', 'YUSD', 'YZUSD', 'ZARM',
        'ZARP', 'ZCHF',
    ),
    "wrapped": (
        'BBTC', 'BGBTC', 'BTC.B', 'CBADA', 'CBBTC', 'CBLTC', 'CBXRP', 'CDCBTC', 'CKBTC', 'EBTC',
        'ENZOBTC', 'ETH:GWETHQ', 'GBTCQ', 'GTBTC', 'GTETH', 'GWETHQ', 'KBTC', 'LBTC', 'OWBTC',
        'RBTC', 'RENBTC', 'SOETH', 'SOL2', 'SWETH', 'TBTC', 'WAETHWETH', 'WAVAX', 'WBNB',
        'WBOT', 'WBTC', 'WBTC2', 'WBTC3', 'WBTC4', 'WBTT', 'WCBTC', 'WCFG', 'WCRO', 'WDAG',
        'WEMIX$', 'WETH', 'WETH2', 'WETH3', 'WETH4', 'WETH5', 'WETH6', 'WETH7', 'WFIL', 'WFLR',
        'WGNK', 'WIMX', 'WIOTX', 'WKROWN', 'WM', 'WMATIC', 'WNCG', 'WNEAR', 'WNXM', 'WOETH',
        'WOKB', 'WPLS', 'WPOL', 'WPROS', 'WRBNT', 'WRON', 'WSEI', 'WSOL', 'WSOMI', 'WSTX',
        'WTAO', 'WTRX', 'WXPL', 'WXRP', 'WXRP2', 'WYLDS', 'XBTC', 'XETH', 'XSOL',
    ),
    "liquid_staking": (
        'AGETH', 'CBETH', 'FWSTETH', 'HLHYPE', 'MSOL', 'P33', 'RSETH', 'WBETH', 'WEETH',
        'WEETH2', 'WSTETH', 'WSTETH2',
    ),
    "tokenized_stocks": (
        '4STOCK', 'AAOIB', 'AAPLB', 'AAPLON', 'AAPLX', 'ABBVX', 'ABTX', 'ACNX', 'AGGON',
        'ALABB', 'ALFW', 'AMATB', 'AMBRX', 'AMDON', 'AMDX', 'AMZNB', 'AMZNX', 'ANTHROPIC',
        'APPX', 'ARKX', 'ASMLB', 'ASMLX', 'AVGOB', 'AVGOX', 'AXTIB', 'AZNX', 'BACX', 'BABAB', 'BC3M',
        'BCOIN', 'BCSPX', 'BMNRB', 'BMNRON', 'BMNRX', 'BNCB', 'BRK.BX', 'BSPX', 'BTGOX',
        'CBRSB', 'CEGX', 'CLSKX', 'CMCSAX', 'COHRB', 'COINB', 'COINON', 'COINX', 'COPXX',
        'CORZX', 'CRCLB', 'CRCLON', 'CRCLX', 'CRDOB', 'CRWDX', 'CSCOX', 'CURR', 'CVXX', 'DAAPL',
        'DCOIN', 'DELLB', 'DHRX', 'DMSFT', 'DMSTR', 'DNVDA', 'DRAMB', 'DSPY', 'DTSLA', 'EEMON',
        'EFAON', 'EMRL.D', 'ETNX', 'EWYB', 'FGRS', 'FLNCB', 'GMEB', 'GMEX', 'GOOGL', 'GOOGLC', 
        'GOOGLB', 'GOOGLON', 'GOOGLX', 'GSB', 'GSX', 'HDX', 'HIMSON', 'HONX', 'HOODB', 'HOODON', 'HOODX', 'IAUON',
        'IBITON', 'IBMB', 'IBMX', 'IEFAON', 'IEMGON', 'IEMGX', 'INTCB', 'INTCON', 'INTCX',
        'IRENB', 'ITOT', 'ITOTON', 'IVVON', 'IWFON', 'IWMX', 'JNJX', 'JPMX', 'KORUB', 'KOX',
        'KRAQX', 'LINX', 'LITEB', 'LLYX', 'MARAX', 'MCDX', 'MDTX', 'METAB', 'METAON', 'METAX',
        'MRKX', 'MRNAON', 'MRVLB', 'MRVLON', 'MRVLX', 'MSFTON', 'MSFTX', 'MSTRB', 'MSTRON',
        'MSTRX', 'MSTR', 'MU', 'MUB', 'MUON', 'MUUB', 'NBISB', 'NFLXB', 'NFLXX', 'NOKB', 'NVDA',
        'NVDAB', 'NVDAON', 'NVDAX', 'NVOX', 'OPENX', 'ORCLB', 'ORCLX', 'PALLX', 'PDDON', 'PEPX',
        'PFEX', 'PGX', 'PLTRB', 'PLTRX', 'PPLTX', 'PREOPAI', 'PRESPCX', 'PYPLB', 'QCOMB',
        'QQQB', 'QQQON', 'QQQX', 'RBLXX', 'RCRCL', 'RGOOGL', 'RIOTX', 'RKLBB', 'RMSTR', 'RMU',
        'RSPCX', 'SCHFX', 'SECZ', 'SGOVON', 'SKHYB', 'SKHYX', 'SLVON', 'SLVX', 'SMCIB', 'SMHB',
        'SNDKB', 'SNDKON', 'SNDKX', 'SNXXB', 'SOFION', 'SOXLB', 'SOXSB', 'SPACEX', 'SPCE',
        'SPCX', 'SPCXB', 'SPCXON', 'SPCXX', 'SPY', 'SPYB', 'SPYON', 'SPYX', 'STRCON', 'STRCX',
        'TIPON', 'TLTON', 'TMOX', 'TQQQX', 'TQQQB', 'TSLAB', 'TSLAON', 'TSLAX', 'TSMB', 'TSMX',
        'TSPACEX', 'UBERX', 'UNHX', 'USARB', 'VCXX', 'VTIX', 'VTX', 'WCOINX', 'WCRCLX', 'WDCB',
        'WGOOGLX', 'WMETAX', 'WMTX', 'WNVDAX', 'WSKHYX', 'WSNDKX', 'WSPCXX', 'WTSLAX', 'WTSPCX',
        'XOMX',
    ),
    "tbill_rwa": (
        'ACRDX', 'ACRED', 'BCAP', 'BIB01', 'BMMF', 'BRSRV', 'BUIDL', 'CETS', 'DEJAAA',
        'DEJTRSY', 'DGLD', 'DITAU', 'ETRUSD', 'EURSAFO', 'EURSPKCC', 'EUTBL', 'FDIT',
        'FIGR_HELOC', 'FILQ-A', 'FIUSD', 'GBPSAFO', 'GGBR', 'GLD', 'GLDX', 'GLDY', 'GOLD',
        'INALPHA', 'JAAA', 'JTRSY', 'KAG', 'KAU', 'MAPOLLO', 'MF-ONE', 'MGLO', 'MGLOBAL',
        'MHYPER', 'MM1-USD', 'MRE7ETH', 'MRE7YIELD', 'MSY', 'MTBILL', 'MWIN', 'NALPHA', 'NOPAL',
        'ONYC', 'OUSG', 'PAXG', 'PC0000015', 'PC0000019', 'PC0000023', 'PC0000027', 'PC0000031',
        'PC0000033', 'PC0000049', 'PC0000077', 'PC0000081', 'PC0000085', 'PC0000089',
        'PC0000097', 'PC0000101', 'PC0000111', 'PC0016245', 'PGOLD', 'PLLDV3', 'RNT', 'SAFO',
        'SAIL.R', 'STAC', 'THBILL', 'UKTBL', 'UMINT', 'USD0++', 'USDR', 'USDY', 'USR', 'USSD',
        'USSI', 'USTB', 'USTBL', 'USYC', 'UTY', 'VBILL', 'VEREM', 'VYUSD', 'XAUM', 'XAUT',
        'XGLD', 'XU3O8', 'YLDS', 'YNUSDX', 'YOUSD',
    ),
    "dead": (
        'BNX', 'BUSD', 'DUSD', 'FEUSD', 'FUSD', 'JOHN', 'PHB', 'SAI', 'USDN', 'USDX', 'USTC',
        'ZSD',
    ),
}

_SYMBOLS = {key: frozenset(syms) for key, syms in _SYMBOLS_RAW.items()}


def excluded_classes(user_keys) -> frozenset:
    """Classes the user excludes; all of them unless saved otherwise."""
    saved = (user_keys or {}).get("asset_filters")
    if not isinstance(saved, dict):
        return frozenset(ASSET_CLASS_KEYS)
    return frozenset(key for key in ASSET_CLASS_KEYS if saved.get(key, True))


@lru_cache(maxsize=64)
def excluded_symbols(classes) -> frozenset:
    """Union of uppercase symbols across the given class keys."""
    result = set()
    for key in classes:
        result |= _SYMBOLS.get(key, frozenset())
    return frozenset(result)


def is_excluded(symbol, excluded) -> bool:
    """True if the symbol (any case) is in the excluded set."""
    return bool(symbol) and symbol.upper() in excluded
