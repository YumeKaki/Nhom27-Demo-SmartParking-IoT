// Local demo only. Bind editor and read-only HTTP endpoint to loopback.
module.exports={uiHost:'127.0.0.1',uiPort:Number(process.env.PARKING_NODE_RED_PORT||1880),
  contextStorage:{default:{module:'memory'}},
  logging:{console:{level:'info',metrics:false,audit:false}},
  externalModules:{autoInstall:false},functionExternalModules:false};
